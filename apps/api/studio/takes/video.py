# SPDX-License-Identifier: AGPL-3.0-or-later
"""Video takes: a shot's chosen keyframe animated as a pair (takes A and B) under one quote, the shot's
chosen take, and frames taken from takes as keyframes (video-takes spec).

Pairs. `quote_pair` runs `policy.can_animate`, resolves the video draft or final model for the shot's
band, assembles the motion prompt (the shot's motion prompt or a typed override, plus chips) and stores a
`take_pairs` row and one quote with two runs: seeds `s` and `s + 1` (unless the model takes no seed). The
runs are ordinary `gen.run` jobs whose target kind is `take` (the design's `gen.take`), so the job monitor's
retry re-quotes them like any generation. On acceptance (`quotes.ACCEPT_HOOKS["take_pair"]`) each take is
written `queued` with its whole lineage; when its run has stored the clip (`runner.TARGET_HOOKS["take"]`)
the take becomes `ready` with the clip's measured length and size, and `events.output_completed("take", id)`
fires. Takes are stored without relying on their audio track (house lesson): the timeline uses audio clips.

Relations: a pair from the chosen keyframe makes `pair` takes; re-roll and re-seed pairs (salvage) make
`reroll` and `reseed` takes, still in slots A and B.

Choosing. `choose` sets `shots.chosen_take_id`, `shots.saved_by` (the relation chain of the chosen take,
newest first) and `shots.reroll_count` (re-roll pairs of the shot made before it) for learning-loop.

Frames. `start_frame` makes a keyframe (relation `last_frame`, `keyframes.source_take_id` set) from a take's
last frame (for the next shot) or a frame at `t` (for a re-seed), as a `render.last_frame` job: ffmpeg only,
recorded as a zero-cost `generation_runs` row with provider `local-ffmpeg`.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import logging
import pathlib
import random
import tempfile
import time
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset
from studio.generation import events, keyframes, model_settings, prompt, quotes, shot_refs
from studio.generation.models import GenerationRun, Keyframe, Quote
from studio.generation.providers.contract import GenRequest, Reference
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler
from studio.projects.errors import ApiError
from studio.takes import ops, policy
from studio.takes.models import Take, TakePair

log = logging.getLogger("studio.takes.video")

PURPOSE = "take_pair"
PAIR_RELATIONS = ("pair", "reroll", "reseed")
TIERS = ("draft", "final")
DEFAULT_FPS = 24
FRAME_KIND = "render.last_frame"
LOCAL_PROVIDER, LOCAL_MODEL = "local-ffmpeg", "ffmpeg"
PAIR_TYPE = {"cut_inside": "selects", "take_whole": "take_whole"}  # shots.pair_type -> take_pairs.pair_type


def refused(code: str, detail: str, status: int = 409, **extra: Any) -> ApiError:
    return ApiError(status, code, detail, **extra)


# --- pair quotes -----------------------------------------------------------------------------------

def _model(db: DB, auth: Any, project_id, shot, tier: str, model_id: str | None):
    step = f"video_{tier}"
    try:
        if model_id:
            params: dict[str, Any] = {}
        else:
            band = shot.complexity_band if shot.complexity_band in model_settings.BANDS else None
            res = model_settings.resolve(db, auth.company_id, project_id, step, band)
            model_id, params = res.model_id, res.params
        cm = model_settings.validate(db, auth.company_id, step, model_id)
    except model_settings.SettingRefused as e:
        raise refused(e.code, e.message) from None
    return model_id, params, cm


def motion_prompt(db: DB, shot, typed: str | None, chip_keys: list[str] | None) -> prompt.Assembled:
    """The motion prompt a take of this shot sends: the shot's motion prompt (or its action) or the typed
    override, then the chosen chips. Lock descriptors are not repeated: the start frame carries identity."""
    return prompt.assemble(shot_prompt=shot.motion_prompt or shot.action or "", typed_override=typed,
                           chips=keyframes.chips_for(db, shot, chip_keys),
                           shot_ref={"shot_id": str(shot.id), "field": "motion_prompt"})


def _start_ref(db: DB, k: Keyframe) -> dict[str, Any]:
    a = db.get(Asset, k.media_id)
    return {"media_id": str(k.media_id), "sha256": a.sha256 if a else None, "role": "start_frame",
            "content_type": a.content_type if a else "image/png", "source": "keyframe",
            "keyframe_id": str(k.id), "note": f"keyframe v{k.n}"}


def _gen_refs(snap: list[dict[str, Any]]) -> list[Reference]:
    return [Reference(name=f"ref{i + 1}", role=r["role"], media_id=r["media_id"], sha256=r.get("sha256"),
                      content_type=r.get("content_type") or "image/png") for i, r in enumerate(snap)]


def _seeds(supports: bool, seed: int | None) -> list[int | None]:
    if not supports:
        return [None, None]
    s = seed if seed is not None else random.SystemRandom().randrange(1, 2**31 - 2)
    return [s, s + 1]


def quote_pair(db: DB, auth: Any, project, shot, keyframe: Keyframe | None, *, tier: str = "draft",
               model_id: str | None = None, relation: str = "pair", seed: int | None = None,
               typed_prompt: str | None = None, chip_keys: list[str] | None = None,
               via: str = "app", context: dict[str, Any] | None = None) -> tuple[Quote, TakePair]:
    """One quote for takes A and B from `keyframe` (the shot's chosen keyframe when None)."""
    if tier not in TIERS:
        raise refused("invalid", "The tier is draft or final.", 422)
    if relation not in PAIR_RELATIONS:
        raise refused("invalid", f"Unknown pair relation {relation!r}.", 422)
    if keyframe is None:
        if shot.chosen_keyframe_id is None:
            raise policy.no_keyframe_chosen(shot)
        keyframe = db.get(Keyframe, shot.chosen_keyframe_id)
    policy.can_animate(db, auth, project, shot, keyframe, relation=relation)
    model_id, params, cm = _model(db, auth, project.id, shot, tier, model_id)
    assembled = motion_prompt(db, shot, typed_prompt, chip_keys)
    if not assembled.prompt.strip():
        raise refused("empty_prompt", f"{shot.code} has no motion prompt yet: write one or type a prompt.", 422)
    start = _start_ref(db, keyframe)
    shot_refs.ensure_seeded(db, shot, created_by=auth.user_id)
    room = max(0, (cm.spec.max_refs or 0) - 1)
    snap = [start] + (shot_refs.snapshot(db, shot.id, limit=room) if room else [])
    seeds = _seeds(cm.spec.supports_seed, seed)
    ks = keyframe.settings or {}
    width, height = ks.get("width"), ks.get("height")
    seconds = float(shot.seconds or 3)
    pair = TakePair(company_id=auth.company_id, project_id=project.id, shot_id=shot.id, keyframe_id=keyframe.id,
                    pair_type=PAIR_TYPE.get(shot.pair_type, "take_whole"), tier=tier, state="quoted",
                    created_by=auth.user_id)
    db.add(pair)
    db.flush()
    settings = {"width": width, "height": height, "seconds": seconds, "fps": DEFAULT_FPS,
                "supports_seed": cm.spec.supports_seed, "params": params,
                **({"seed_note": "This model does not take a seed."} if not cm.spec.supports_seed else {})}
    runs = []
    for slot, s in zip(("A", "B"), seeds, strict=True):
        req = GenRequest(model_id=model_id, operation="video.i2v", prompt=assembled.prompt,
                         references=_gen_refs(snap), seed=s, width=width, height=height, seconds=seconds,
                         fps=DEFAULT_FPS, params=params)
        spec = {"pair_id": str(pair.id), "shot_id": str(shot.id), "slot": slot, "relation": relation,
                "tier": tier, "keyframe_id": str(keyframe.id), "motion_prompt_typed": assembled.typed,
                "motion_prompt_sent": assembled.prompt, "prompt_parts": assembled.parts_json(),
                "chips": assembled.chips, "references": snap, "model_id": model_id,
                "provider_id": cm.provider_id, "seed": s, "settings": settings}
        runs.append(quotes.RunSpec(req, {"kind": "take", "take": spec}, label=f"take {slot} ({relation})"))
    try:
        q = quotes.create(db, auth, project.id, purpose=PURPOSE, runs=runs, via=via,
                          context={"shot_id": str(shot.id), "pair_id": str(pair.id), "kind": relation,
                                   "keyframe_id": str(keyframe.id), **(context or {})})
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None
    pair.quote_id = q.id
    db.flush()
    return q, pair


# --- rows ------------------------------------------------------------------------------------------

def next_n(db: DB, shot_id: uuid.UUID) -> int:
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"take-n:{shot_id}"})
    return int(db.scalar(select(func.coalesce(func.max(Take.n), 0)).where(Take.shot_id == shot_id)) or 0) + 1


def on_accept(db: DB, q: Quote, index: int, run: dict[str, Any]) -> dict[str, Any]:
    target = run.get("target") or {}
    if "take" not in target and target.get("take_id"):  # a retry: the same row runs again
        t = db.get(Take, uuid.UUID(target["take_id"]))
        if t is not None:
            t.state, t.error, t.quote_id = "queued", None, q.id
            _pair_state(db, t.pair_id, "running")
            db.flush()
        return dict(target)
    spec = target["take"]
    pair_id = uuid.UUID(spec["pair_id"]) if spec.get("pair_id") else None
    shot_id = uuid.UUID(spec["shot_id"])
    n = None
    if pair_id is not None:  # A and B share their number
        n = db.scalar(select(Take.n).where(Take.pair_id == pair_id).limit(1))
    ack = {"acknowledged": list(q.acknowledged or []), "warnings": list(q.warnings or [])} if q.warnings else None
    t = Take(company_id=q.company_id, project_id=q.project_id, shot_id=shot_id, pair_id=pair_id,
             slot=spec.get("slot"), n=n or next_n(db, shot_id), tier=spec.get("tier") or "draft",
             relation=spec["relation"],
             parent_take_id=uuid.UUID(spec["parent_take_id"]) if spec.get("parent_take_id") else None,
             keyframe_id=uuid.UUID(spec["keyframe_id"]) if spec.get("keyframe_id") else None,
             motion_prompt_typed=spec.get("motion_prompt_typed") or "",
             motion_prompt_sent=spec.get("motion_prompt_sent") or "", prompt_parts=spec.get("prompt_parts") or [],
             chips=spec.get("chips") or [], references=spec.get("references") or [], model_id=spec["model_id"],
             provider_id=spec["provider_id"], seed=spec.get("seed"),
             settings={**(spec.get("settings") or {}), "params": run["request"].get("params") or {}},
             ops=spec.get("ops") or {}, quote_id=q.id, licence_ack=ack, state="queued", created_by=q.created_by)
    db.add(t)
    if pair_id is not None:
        _pair_state(db, pair_id, "running")
    db.flush()
    return {"kind": "take", "take_id": str(t.id)}


def _pair_state(db: DB, pair_id: uuid.UUID | None, state: str) -> None:
    if pair_id is None:
        return
    p = db.get(TakePair, pair_id)
    if p is not None:
        p.state = state


def _probe_stored(media_id: uuid.UUID, key: str) -> ops.ClipInfo | None:
    from studio.media.store import get_store
    store = get_store()
    try:
        path = store.local_path(key)
        if path is not None and pathlib.Path(path).is_file():
            return ops.probe(path)
        with tempfile.TemporaryDirectory(prefix="take-") as tmp:
            p = pathlib.Path(tmp) / "take.mp4"
            p.write_bytes(store.get(key))
            return ops.probe(p)
    except Exception as e:  # noqa: BLE001 - the take is kept; its length then comes from the request
        log.warning("could not probe take media %s: %s", media_id, e)
        return None


def _fill_clip_info(db: DB, t: Take) -> None:
    """Length, frame rate and size from the stored clip, else from the settings the take asked for."""
    a = db.get(Asset, t.media_id)
    info = _probe_stored(t.media_id, a.key) if a else None
    s = t.settings or {}
    if info is not None:
        t.duration_s, t.fps = Decimal(str(info.duration_s)), Decimal(str(info.fps))
        t.width, t.height = info.width, info.height
    else:
        t.duration_s = Decimal(str(s["seconds"])) if s.get("seconds") else None
        t.fps = Decimal(str(s["fps"])) if s.get("fps") else None
        t.width, t.height = s.get("width"), s.get("height")


def on_stored(db: DB, target: dict[str, Any], run, asset_ids: list[uuid.UUID]) -> None:
    t = db.get(Take, uuid.UUID(target["take_id"]))
    if t is None:
        return
    t.media_id = asset_ids[0] if asset_ids else None
    t.state, t.run_id, t.error = ("ready" if asset_ids else "failed"), run.id, None
    if t.media_id is not None:
        _fill_clip_info(db, t)
    db.flush()
    refresh_pair(db, t.pair_id)
    events.output_completed("take", t.id)


def refresh_pair(db: DB, pair_id: uuid.UUID | None) -> None:
    """A pair is ready when both its takes are; failed when one failed and none is still going."""
    if pair_id is None:
        return
    p = db.get(TakePair, pair_id)
    if p is None:
        return
    states = list(db.scalars(select(Take.state).where(Take.pair_id == pair_id, Take.slot.is_not(None))))
    if not states:
        return
    if any(s in ("queued", "running") for s in states):
        p.state = "running"
    elif all(s == "ready" for s in states):
        p.state = "ready"
    elif any(s == "failed" for s in states):
        p.state = "failed"
    else:
        p.state = "cancelled"
    db.flush()


def latest_jobs(db: DB, key: str, ids: list[str]) -> dict[str, tuple]:
    """Each target's latest job: (state, error, run id, first stored output) by `input.target.<key>`."""
    rows = db.execute(text(
        "select distinct on (j.input->'target'->>:k) j.input->'target'->>:k, j.state, j.error, "
        "       (select g.id from generation_runs g where g.job_id = j.id order by g.started_at desc limit 1), "
        "       (select g.output_media_ids[1] from generation_runs g where g.job_id = j.id "
        "        order by g.started_at desc limit 1) "
        "from jobs j where j.input->'target'->>:k = any(:ids) "
        "order by j.input->'target'->>:k, j.created_at desc"), {"k": key, "ids": ids}).all()
    return {r[0]: tuple(r[1:]) for r in rows}


def guarded_sync(db: DB, table: str, key: str, rows: list) -> list:
    """Bring open (queued/running) rows of `table` up to date with their latest job, never overwriting what
    the worker stored. The worker's store hook may be writing the same row at this moment, so every write is
    a conditional UPDATE (`... and state in ('queued', 'running')`): waiting on the worker's row lock,
    Postgres re-checks the condition against the committed row, so a stored `ready` stays. A succeeded job
    whose row is still open (an earlier lost update) is healed to `ready` from the run's stored output.
    Returns the rows written (re-read), whichever write won. (Same as generation-core's keyframes.)"""
    if not rows:
        return []
    jobs = latest_jobs(db, key, [str(r.id) for r in rows])
    guard = " where id = :id and state in ('queued', 'running')"
    attempted = []
    for r in rows:
        state, error, run_id, media_id = jobs.get(str(r.id), (None, None, None, None))
        if state == "running" and r.state == "queued":
            db.execute(text(f"update {table} set state = 'running'" + guard), {"id": r.id})
        elif state in ("failed", "cancelled"):
            db.execute(text(f"update {table} set state = :s, error = :e" + guard), {"id": r.id, "s": state, "e": error})
        elif state == "succeeded" and (r.media_id is not None or media_id is not None):
            db.execute(text(f"update {table} set state = 'ready', error = null, media_id = coalesce(media_id, :m), "
                            "run_id = coalesce(run_id, :r)" + guard), {"id": r.id, "m": media_id, "r": run_id})
        else:
            continue
        attempted.append(r)
    for r in attempted:
        db.refresh(r)
    return attempted


def sync_states(db: DB, takes: list[Take]) -> None:
    """Bring queued/running takes up to date with their job (see `guarded_sync`); a take healed to ready
    gets its clip's length, rate and size, and its pair is refreshed."""
    open_ = [t for t in takes if t.state in ("queued", "running") and t.quote_id is not None]
    written = guarded_sync(db, "takes", "take_id", open_)
    for t in written:
        if t.state == "ready" and t.duration_s is None:
            _fill_clip_info(db, t)
    if written:
        db.flush()
    for pid in {t.pair_id for t in written}:
        refresh_pair(db, pid)


def for_shot(db: DB, shot_id: uuid.UUID) -> list[Take]:
    ts = list(db.scalars(select(Take).where(Take.shot_id == shot_id)
                         .order_by(Take.n, Take.slot.nulls_last(), Take.created_at)))
    sync_states(db, ts)
    return ts


def earlier(db: DB, t: Take) -> list[Take]:
    out, seen, cur = [], {t.id}, t
    while cur.parent_take_id is not None and cur.parent_take_id not in seen:
        cur = db.get(Take, cur.parent_take_id)
        if cur is None:
            break
        seen.add(cur.id)
        out.append(cur)
    return out


def later(db: DB, t: Take) -> list[Take]:
    """Takes derived from `t`: by parent (salvage, region edit), and selects that cut from it."""
    out: list[Take] = []
    frontier, seen = [t.id], {t.id}
    while frontier:
        kids = list(db.scalars(select(Take).where(Take.parent_take_id.in_(frontier)).order_by(Take.created_at)))
        kids = [k for k in kids if k.id not in seen]
        seen.update(k.id for k in kids)
        out.extend(kids)
        frontier = [k.id for k in kids]
    if t.pair_id is not None:
        for s in db.scalars(select(Take).where(Take.pair_id == t.pair_id, Take.relation == "selects")
                            .order_by(Take.created_at)):
            used = {r.get("take_id") for r in (s.ops or {}).get("selects") or []}
            if str(t.id) in used and s.id not in seen:
                seen.add(s.id)
                out.append(s)
    return out


# --- choosing --------------------------------------------------------------------------------------

def relation_chain(db: DB, t: Take) -> list[str]:
    return [t.relation] + [x.relation for x in earlier(db, t)]


def choose(db: DB, shot, t: Take) -> dict[str, Any]:
    if t.shot_id != shot.id:
        raise refused("not_found", "That take belongs to another shot.", 404)
    if t.state != "ready" or t.media_id is None:
        raise refused("take_not_ready", f"Take {t.n}{t.slot or ''} has no finished clip yet.")
    chain = relation_chain(db, t)
    rerolls = db.scalar(text(
        "select count(distinct pair_id) from takes where shot_id = :s and relation = 'reroll' "
        "and pair_id is not null and created_at <= :at"), {"s": shot.id, "at": t.created_at}) or 0
    shot.chosen_take_id = t.id
    shot.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    import json
    db.execute(text("update shots set saved_by = cast(:c as jsonb), reroll_count = :r where id = :s"),
               {"c": json.dumps(chain), "r": int(rerolls), "s": shot.id})
    return {"saved_by": chain, "reroll_count": int(rerolls)}


def shot_extras(db: DB, shot_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(text("select saved_by, reroll_count from shots where id = :s"), {"s": shot_id}).one()
    return {"saved_by": list(row.saved_by or []), "reroll_count": int(row.reroll_count or 0)}


def summary(db: DB, project_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """Per shot: the chosen take (id, media, relation) and how many takes exist (storyboard cards)."""
    counts = dict(db.execute(select(Take.shot_id, func.count()).where(Take.project_id == project_id)
                             .group_by(Take.shot_id)).all())
    from studio.preproduction.models import Shot
    out: dict[str, dict[str, Any]] = {}
    for s in db.scalars(select(Shot).where(Shot.project_id == project_id, Shot.archived_at.is_(None))):
        chosen = db.get(Take, s.chosen_take_id) if s.chosen_take_id else None
        n = int(counts.get(s.id, 0))
        if n == 0 and chosen is None:
            continue
        out[str(s.id)] = {"take_count": n, "chosen_take_id": str(chosen.id) if chosen else None,
                          "chosen_media_id": str(chosen.media_id) if chosen and chosen.media_id else None,
                          "chosen_label": f"Take {chosen.n}{chosen.slot or ''}" if chosen else None,
                          "chosen_relation": chosen.relation if chosen else None}
    return out


# --- frames as keyframes ---------------------------------------------------------------------------

def neighbour_shot(db: DB, shot, step: int):
    """The shot `step` places after `shot` in film order (-1: the one before), or None."""
    from studio.preproduction.order import film_order
    ordered = film_order(db, shot.project_id)
    idx = next((i for i, s in enumerate(ordered) if s.id == shot.id), None)
    if idx is None or not 0 <= idx + step < len(ordered):
        return None
    return ordered[idx + step]


def start_frame(db: DB, take: Take, target_shot, *, t: float | None, by: uuid.UUID | None) -> tuple[Keyframe, Any]:
    """Queue a frame of `take` (its last frame when `t` is None) as a new keyframe of `target_shot`."""
    if take.state != "ready" or take.media_id is None:
        raise refused("take_not_ready", f"Take {take.n}{take.slot or ''} has no finished clip yet.")
    if t is not None:
        dur = float(take.duration_s) if take.duration_s is not None else None
        if t < 0 or (dur is not None and t > dur + 1e-6):
            raise refused("invalid", f"The frame time must lie within the take (0–{dur:g} s).", 422)
    k = Keyframe(company_id=take.company_id, project_id=take.project_id, shot_id=target_shot.id,
                 n=keyframes._next_n(db, {"shot_id": str(target_shot.id)}), tier=take.tier, relation="last_frame",
                 state="queued", prompt_typed="", prompt_sent="", prompt_parts=[], chips=list(take.chips or []),
                 references=[], lock_versions={}, model_id=LOCAL_MODEL, provider_id=LOCAL_PROVIDER, seed=None,
                 settings={"frame": "last" if t is None else t, "source_take_id": str(take.id),
                           "source_shot_id": str(take.shot_id)},
                 created_by=by)
    db.add(k)
    db.flush()
    db.execute(text("update keyframes set source_take_id = :t where id = :k"), {"t": take.id, "k": k.id})
    job = queue.enqueue(db, take.company_id, FRAME_KIND,
                        {"keyframe_id": str(k.id), "take_id": str(take.id), "t": t},
                        project_id=take.project_id, created_by=by, max_attempts=1)
    return k, job


def source_take_id(db: DB, keyframe_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(text("select source_take_id from keyframes where id = :k"), {"k": keyframe_id})


@dataclasses.dataclass
class _FrameJob:
    keyframe_id: uuid.UUID
    project_id: uuid.UUID
    run_id: uuid.UUID
    key: str
    shot_code: str


def _frame_load(ctx: JobContext) -> _FrameJob:
    from studio.preproduction.models import Shot
    with tenant_session(ctx.company_id) as db:
        k = db.get(Keyframe, uuid.UUID(ctx.input["keyframe_id"]))
        take = db.get(Take, uuid.UUID(ctx.input["take_id"]))
        if k is None or take is None:
            raise LookupError("the keyframe or its take is gone")
        asset = db.get(Asset, take.media_id) if take.media_id else None
        if asset is None:
            raise LookupError("the take's video is gone")
        run = GenerationRun(company_id=ctx.company_id, project_id=k.project_id, job_id=ctx.id,
                            created_by=ctx.job.created_by, provider_id=LOCAL_PROVIDER, model_id=LOCAL_MODEL,
                            operation="video.frame",
                            request={"source_take_id": str(take.id), "source_media_id": str(asset.id),
                                     "t": ctx.input.get("t")},
                            target={"kind": "keyframe", "keyframe_id": str(k.id)}, cost_usd=Decimal(0),
                            charged=False)
        db.add(run)
        k.state = "running"
        db.flush()
        shot = db.get(Shot, k.shot_id)
        return _FrameJob(k.id, k.project_id, run.id, asset.key, shot.code if shot else "shot")


def _frame_finish(ctx: JobContext, fj: _FrameJob, *, error: str | None = None, media_id: uuid.UUID | None = None,
                  frame: dict[str, Any] | None = None, wall_s: float = 0.0) -> None:
    from studio.preproduction.models import Shot
    with tenant_session(ctx.company_id) as db:
        k = db.get(Keyframe, fj.keyframe_id)
        run = db.get(GenerationRun, fj.run_id)
        run.finished_at, run.wall_s = dt.datetime.now(dt.UTC), Decimal(str(round(wall_s, 3)))
        k.run_id = run.id
        if error is not None:
            run.state, run.error = "failed", error
            k.state, k.error = "failed", error
            return
        run.state, run.output_media_ids = "succeeded", [media_id]
        k.media_id, k.state = media_id, "ready"
        k.settings = {**(k.settings or {}), "frame_info": frame or {},
                      "width": (frame or {}).get("width"), "height": (frame or {}).get("height")}
        shot = db.get(Shot, k.shot_id)
        # a shot that starts from the previous shot's last frame and has no keyframe yet starts from this one
        if (shot is not None and shot.chosen_keyframe_id is None and k.settings.get("frame") == "last"
                and shot.keyframe_origin == "previous_last_frame"):
            shot.chosen_keyframe_id = k.id


@handler(FRAME_KIND, pool="render", max_attempts=1)
def frame_job(ctx: JobContext) -> dict:
    from studio.media.store import get_store
    fj = _frame_load(ctx)
    store = get_store()
    started = time.monotonic()
    t = ctx.input.get("t")
    with tempfile.TemporaryDirectory(prefix="frame-") as tmp:
        src = store.local_path(fj.key)
        if src is None or not pathlib.Path(src).is_file():
            src = pathlib.Path(tmp) / "take.mp4"
            src.write_bytes(store.get(fj.key))
        dst = pathlib.Path(tmp) / "frame.png"
        try:
            frame = ops.grab_frame(src, dst, None if t is None else float(t))
        except (ops.OpError, ops.FfmpegError) as e:
            _frame_finish(ctx, fj, error=str(e), wall_s=time.monotonic() - started)
            queue.fail(dataclasses.replace(ctx.job, max_attempts=ctx.job.attempt), str(e))
            raise Cancelled() from e
        data = dst.read_bytes()
    asset_id = uuid.uuid4()
    key = f"{ctx.company_id}/{fj.project_id}/{asset_id}"
    store.put(key, data, "image/png")
    try:
        with tenant_session(ctx.company_id) as db:
            what = "last" if t is None else f"{float(t):g}s"
            db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=fj.project_id, key=key,
                         filename=f"{fj.shot_code}-frame-{what}.png"[:255], content_type="image/png",
                         size=len(data), sha256=hashlib.sha256(data).hexdigest(), created_by=ctx.job.created_by))
        _frame_finish(ctx, fj, media_id=asset_id, frame=frame, wall_s=time.monotonic() - started)
    except Exception:
        store.delete(key)
        raise
    events.output_completed("keyframe", fj.keyframe_id)
    return {"keyframe_id": str(fj.keyframe_id), "media_id": str(asset_id), "run_id": str(fj.run_id),
            "frame": frame}


def take_label(t: Take) -> str:
    """"Take 1A", or "Take 2A (salvage)" for takes that are not part of a pair."""
    return f"Take {t.n}{t.slot or ''}" + ("" if t.relation == "pair" else f" ({t.relation.replace('_', '-')})")


def register() -> None:
    """Runs on import, so the worker (which imports this module through the job registry) has the hooks
    and the review subject kind `take` as well as the API: a take stored by the worker queues its check."""
    from studio.generation import runner
    from studio.takes import subjects
    quotes.ACCEPT_HOOKS[PURPOSE] = on_accept
    runner.TARGET_HOOKS["take"] = on_stored
    subjects.register()


register()
