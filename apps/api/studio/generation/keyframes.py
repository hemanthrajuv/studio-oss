# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyframes: drafts first, finals only from a chosen draft, every frame with its full lineage.

A keyframe request becomes a quote (purpose `keyframe`): one run per keyframe, whose target carries the
whole lineage (prompt as typed and as sent, tagged parts, chips with pack versions, the shot's references
snapshotted with checksums, lock versions, model, seed, settings). When the quote is accepted
(`quotes.ACCEPT_HOOKS["keyframe"]`) each keyframe row is written `queued`; when its run has stored the
picture (`runner.TARGET_HOOKS["keyframe"]`) the row becomes `ready`, a lock test made from it gets the
picture (origin generated, verdict pending), and `events.output_completed("keyframe", id)` fires.

Gate D: draft, final and re-roll quotes call `gates.require_passed(db, project, "generation")`; lock test
images do not (their plate is already a kept picture).

Needs a look: keyframes whose lineage names a lock version that is no longer held, or a chip whose pack
has moved to another version, are marked (with reasons) whenever keyframes are read; nothing is changed
or regenerated.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import random
import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.generation import events, model_settings, presets, prompt, quotes, shot_refs
from studio.generation.models import Keyframe, PresetEntry, Quote
from studio.generation.providers.contract import GenRequest, Reference
from studio.projects.errors import ApiError

PURPOSE = "keyframe"
MAX_DRAFTS = 8
DEFAULT_SIZE = (1344, 768)
CHOOSE_A_DRAFT = "Choose a draft first: a final is rendered only from the shot's chosen draft."


class KeyframeRefused(ApiError):
    pass


def refused(code: str, detail: str, status: int = 409, **extra) -> KeyframeRefused:
    return KeyframeRefused(status, code, detail, **extra)


# --- inputs ----------------------------------------------------------------------------------------

def _model(db: DB, company_id, project_id, step: str, band: str | None, model_id: str | None):
    """(model_id, params, catalogue entry) for the step, or a 409 naming why not."""
    try:
        if model_id:
            params: dict[str, Any] = {}
        else:
            res = model_settings.resolve(db, company_id, project_id, step, band if band in model_settings.BANDS else None)
            model_id, params = res.model_id, res.params
        cm = model_settings.validate(db, company_id, step, model_id)
    except model_settings.SettingRefused as e:
        raise refused(e.code, e.message) from None
    return model_id, params, cm


def _card_outfit(db: DB, asset) -> str | None:
    from studio.preproduction.library import card_of
    _item, version = card_of(db, asset)
    data = (version.data if version is not None else None) or {}
    if not isinstance(data, dict):
        return None
    for k in ("wardrobe", "outfit", "costume"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def characters(db: DB, shot, refs: list[dict[str, Any]]) -> list[prompt.Character]:
    from studio.preproduction.library import held_lock
    wardrobe_subjects = {r["subject_asset_id"] for r in refs if r["role"] == "wardrobe" and r.get("subject_asset_id")}
    out = []
    for a in shot_refs.beat_cast(db, shot).characters:
        lock = held_lock(db, a.id)
        out.append(prompt.Character(
            name=a.name, asset_id=a.id, lock_id=lock.id if lock else None, lock_version=lock.n if lock else None,
            descriptor=lock.descriptor if lock else None, outfit=_card_outfit(db, a),
            wardrobe_reference=str(a.id) in wardrobe_subjects))
    return out


def chips_for(db: DB, shot, keys: list[str] | None) -> list[presets.Chip]:
    installed = presets.installed(db)
    if keys is None:
        return presets.preselect(presets.shot_plan(shot), installed)
    by_key = {c.key: c for c in installed}
    unknown = [k for k in keys if k not in by_key]
    if unknown:
        raise refused("unknown_chip", f"No installed preset {', '.join(unknown)}.", 422)
    return presets.normalise([by_key[k] for k in keys])


def _gen_refs(snap: list[dict[str, Any]]) -> list[Reference]:
    return [Reference(name=f"ref{i + 1}", role=r["role"], media_id=r["media_id"],
                      content_type=r.get("content_type") or "image/png") for i, r in enumerate(snap)]


def _seeds(n: int, avoid: set[int] = frozenset()) -> list[int]:
    rnd = random.SystemRandom()
    out: list[int] = []
    while len(out) < n:
        s = rnd.randrange(1, 2**31 - 1)
        if s not in avoid and s not in out:
            out.append(s)
    return out


@dataclasses.dataclass
class Plan:
    """One keyframe to make: everything its lineage records."""
    tier: str
    relation: str
    parent_id: uuid.UUID | None
    shot_id: uuid.UUID | None
    lock_test_id: uuid.UUID | None
    assembled: prompt.Assembled
    references: list[dict[str, Any]]
    model_id: str
    provider_id: str
    seed: int | None
    settings: dict[str, Any]
    params: dict[str, Any]

    def run(self) -> quotes.RunSpec:
        w, h = self.settings.get("width"), self.settings.get("height")
        req = GenRequest(model_id=self.model_id, operation="image.generate", prompt=self.assembled.prompt,
                         references=_gen_refs(self.references), seed=self.seed, width=w, height=h,
                         params=self.params)
        spec = {"shot_id": str(self.shot_id) if self.shot_id else None,
                "lock_test_id": str(self.lock_test_id) if self.lock_test_id else None,
                "tier": self.tier, "relation": self.relation,
                "parent_id": str(self.parent_id) if self.parent_id else None,
                "prompt_typed": self.assembled.typed, "prompt_sent": self.assembled.prompt,
                "prompt_parts": self.assembled.parts_json(), "chips": self.assembled.chips,
                "references": self.references, "lock_versions": self.assembled.lock_versions,
                "model_id": self.model_id, "provider_id": self.provider_id, "seed": self.seed,
                "settings": self.settings}
        return quotes.RunSpec(req, {"kind": "keyframe", "keyframe": spec},
                              label=f"{self.tier} keyframe ({self.relation})")


def _settings(params: dict[str, Any], cm, **extra) -> dict[str, Any]:
    w, h = params.get("width", DEFAULT_SIZE[0]), params.get("height", DEFAULT_SIZE[1])
    return {"width": w, "height": h, "supports_seed": cm.spec.supports_seed, **extra}


def _quote(db: DB, auth, project_id, plans: list[Plan], context: dict[str, Any], via: str = "app") -> Quote:
    try:
        return quotes.create(db, auth, project_id, purpose=PURPOSE, runs=[p.run() for p in plans],
                             context=context, via=via)
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None


def gate_d(db: DB, project) -> None:
    """Refuse keyframe work until the references gate has passed, naming what it still misses."""
    from studio.projects import gates, registry
    try:
        gates.require_passed(db, project.id, "generation")
    except gates.GateClosed as e:
        missing = registry.unmet(db, project, e.kind)
        raise refused("gate_closed", f"{e.gate} ({e.stage_name}) has not passed yet"
                      + (f": {'; '.join(missing)}." if missing else "."),
                      gate=e.gate, stage_id=str(e.stage_id), missing=missing,
                      link=f"/p/{project.id}/{e.kind}") from None


# --- quotes ----------------------------------------------------------------------------------------

def assemble_for_shot(db: DB, auth, shot, typed_prompt: str | None, chip_keys: list[str] | None,
                      max_refs: int | None) -> tuple[prompt.Assembled, list[dict[str, Any]]]:
    """The prompt a draft of this shot would send, and the references it would carry."""
    shot_refs.ensure_seeded(db, shot, created_by=auth.user_id)
    snap = shot_refs.snapshot(db, shot.id, limit=max_refs or None)
    assembled = prompt.assemble(shot_prompt=shot.keyframe_prompt or shot.action or "", typed_override=typed_prompt,
                                characters=characters(db, shot, snap), chips=chips_for(db, shot, chip_keys),
                                shot_ref={"shot_id": str(shot.id), "field": "keyframe_prompt"})
    return assembled, snap


def preview(db: DB, auth, project, shot, *, typed_prompt: str | None = None, chip_keys: list[str] | None = None,
            model_id: str | None = None) -> dict[str, Any]:
    """What "Get quote" would send, before quoting: parts with their sources, lint, references, gate state.
    No model set yet is not an error here; the references are then not cut to a model's limit."""
    from studio.generation import catalog, prompt_lint
    max_refs, gate = None, None
    if model_id is None:
        res = model_settings.try_resolve(db, auth.company_id, project.id, "keyframe_draft",
                                         shot.complexity_band if shot.complexity_band in model_settings.BANDS else None)
        model_id = res.model_id if res else None
    cm = catalog.find(db, auth.company_id, model_id) if model_id else None
    if cm is not None:
        max_refs = cm.spec.max_refs
    try:
        gate_d(db, project)
    except KeyframeRefused as e:
        gate = {"detail": e.detail, **{k: v for k, v in e.extra.items()}}
    assembled, snap = assemble_for_shot(db, auth, shot, typed_prompt, chip_keys, max_refs)
    return {"prompt_typed": assembled.typed, "prompt_sent": assembled.prompt, "parts": assembled.parts_json(),
            "lint": [w.as_dict() for w in prompt_lint.lint(assembled.parts)], "warnings": assembled.warnings_json(),
            "chips": assembled.chips, "lock_versions": assembled.lock_versions, "references": snap,
            "model_id": model_id, "gate_closed": gate}


def quote_drafts(db: DB, auth, project, shot, *, count: int = 4, model_id: str | None = None,
                 typed_prompt: str | None = None, chip_keys: list[str] | None = None, via: str = "app") -> Quote:
    if not 1 <= count <= MAX_DRAFTS:
        raise refused("invalid", f"Ask for 1 to {MAX_DRAFTS} drafts.", 422)
    gate_d(db, project)
    model_id, params, cm = _model(db, auth.company_id, project.id, "keyframe_draft", shot.complexity_band, model_id)
    assembled, snap = assemble_for_shot(db, auth, shot, typed_prompt, chip_keys, cm.spec.max_refs)
    if not assembled.prompt.strip():
        raise refused("empty_prompt", "This shot has no keyframe prompt yet: write one or type a prompt.", 422)
    seeds = _seeds(count) if cm.spec.supports_seed else [None] * count
    plans = [Plan("draft", "new", None, shot.id, None, assembled, snap, model_id, cm.provider_id, s,
                  _settings(params, cm), params) for s in seeds]
    return _quote(db, auth, project.id, plans, {"shot_id": str(shot.id), "kind": "drafts"}, via)


def _from_keyframe(k: Keyframe) -> prompt.Assembled:
    parts = [prompt.Part(p["text"], p["source_kind"], p.get("source_ref") or {}) for p in k.prompt_parts or []]
    return prompt.Assembled(parts=parts, prompt=k.prompt_sent, typed=k.prompt_typed, warnings=[],
                            lock_versions=dict(k.lock_versions or {}), chips=list(k.chips or []))


def quote_final(db: DB, auth, project, shot, draft: Keyframe, *, model_id: str | None = None,
                via: str = "app") -> Quote:
    if draft.tier != "draft" or shot.chosen_keyframe_id != draft.id or draft.state != "ready":
        raise refused("choose_a_draft", CHOOSE_A_DRAFT)
    gate_d(db, project)
    model_id, params, cm = _model(db, auth.company_id, project.id, "keyframe_final", shot.complexity_band, model_id)
    honoured = cm.spec.supports_seed and draft.seed is not None
    settings = _settings(params, cm, seed_from_draft=honoured,
                         **({} if honoured else {"seed_note": "The final model does not accept a seed; "
                                                              "the draft's seed was not used."}))
    plan = Plan("final", "final", draft.id, shot.id, None, _from_keyframe(draft), list(draft.references or []),
                model_id, cm.provider_id, draft.seed if honoured else None, settings, params)
    return _quote(db, auth, project.id, [plan], {"shot_id": str(shot.id), "kind": "final",
                                                 "draft_id": str(draft.id)}, via)


def quote_reroll(db: DB, auth, project, k: Keyframe, *, via: str = "app") -> Quote:
    if k.shot_id is not None:
        gate_d(db, project)
    from studio.generation import catalog
    cm = catalog.find(db, auth.company_id, k.model_id)
    if cm is None or not cm.available:
        raise refused("unavailable", f"{k.model_id} is not available any more; choose another model.")
    seed = _seeds(1, {k.seed} if k.seed is not None else set())[0] if cm.spec.supports_seed else None
    params = dict((k.settings or {}).get("params") or {})
    plan = Plan(k.tier, "reroll", k.id, k.shot_id, k.lock_test_id, _from_keyframe(k), list(k.references or []),
                k.model_id, k.provider_id, seed, {**(k.settings or {}), "rerolled_from": str(k.id)}, params)
    return _quote(db, auth, project.id, [plan], {"shot_id": str(k.shot_id) if k.shot_id else None, "kind": "reroll",
                                                 "source_id": str(k.id)}, via)


def quote_lock_tests(db: DB, auth, project, lock, *, model_id: str | None = None, via: str = "app") -> Quote:
    """One image per test of the lock version, from its descriptor, plate and the test's purpose."""
    from studio.preproduction.models import LibraryAsset, LockTest
    tests = list(db.scalars(select(LockTest).where(LockTest.lock_id == lock.id).order_by(LockTest.idx)))
    if not tests:
        raise refused("no_tests", "This lock version has no tests to make images for.")
    if lock.plate_media_id is None:
        raise refused("no_plate", "Add the lock's plate picture first.")
    model_id, params, cm = _model(db, auth.company_id, project.id, "keyframe_draft", None, model_id)
    asset = db.get(LibraryAsset, lock.asset_id)
    from studio.db.models import Asset
    plate = db.get(Asset, lock.plate_media_id)
    snap = [{"media_id": str(lock.plate_media_id), "sha256": plate.sha256 if plate else None, "role": "identity",
             "note": f"{asset.name} lock v{lock.n} plate", "source": "lock_plate", "lock_id": str(lock.id),
             "subject_asset_id": str(asset.id), "content_type": plate.content_type if plate else "image/png"}]
    ch = prompt.Character(asset.name, asset_id=asset.id, lock_id=lock.id, lock_version=lock.n,
                          descriptor=lock.descriptor)
    plans = []
    seeds = _seeds(len(tests)) if cm.spec.supports_seed else [None] * len(tests)
    for t, seed in zip(tests, seeds, strict=True):
        base = f"{t.purpose}: {t.hint}" if t.hint else t.purpose
        assembled = prompt.assemble(shot_prompt=base, characters=[ch],
                                    shot_ref={"lock_test_id": str(t.id), "field": "purpose"})
        plans.append(Plan("draft", "new", None, None, t.id, assembled, snap, model_id, cm.provider_id, seed,
                          _settings(params, cm, lock_test=t.idx), params))
    return _quote(db, auth, project.id, plans, {"lock_id": str(lock.id), "kind": "lock_tests"}, via)


# --- rows ------------------------------------------------------------------------------------------

def _next_n(db: DB, spec: dict[str, Any]) -> int:
    col, val = (Keyframe.shot_id, spec["shot_id"]) if spec.get("shot_id") else (Keyframe.lock_test_id,
                                                                                spec["lock_test_id"])
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"keyframe-n:{val}"})
    return (db.scalar(select(func.max(Keyframe.n)).where(col == uuid.UUID(str(val)))) or 0) + 1


def on_accept(db: DB, q: Quote, index: int, run: dict[str, Any]) -> dict[str, Any]:
    if "keyframe" not in run["target"] and run["target"].get("keyframe_id"):  # a retry: the same row runs again
        k = db.get(Keyframe, uuid.UUID(run["target"]["keyframe_id"]))
        if k is not None:
            k.state, k.error, k.quote_id = "queued", None, q.id
            db.flush()
        return dict(run["target"])
    spec = run["target"]["keyframe"]
    ack = {"acknowledged": list(q.acknowledged or []), "warnings": list(q.warnings or [])} if q.warnings else None
    k = Keyframe(company_id=q.company_id, project_id=q.project_id,
                 shot_id=uuid.UUID(spec["shot_id"]) if spec.get("shot_id") else None,
                 lock_test_id=uuid.UUID(spec["lock_test_id"]) if spec.get("lock_test_id") else None,
                 n=_next_n(db, spec), tier=spec["tier"], relation=spec["relation"],
                 parent_id=uuid.UUID(spec["parent_id"]) if spec.get("parent_id") else None, state="queued",
                 prompt_typed=spec["prompt_typed"], prompt_sent=spec["prompt_sent"], prompt_parts=spec["prompt_parts"],
                 chips=spec["chips"], references=spec["references"], lock_versions=spec["lock_versions"],
                 model_id=spec["model_id"], provider_id=spec["provider_id"], seed=spec.get("seed"),
                 settings={**(spec.get("settings") or {}), "params": run["request"].get("params") or {}},
                 quote_id=q.id, licence_ack=ack, created_by=q.created_by)
    db.add(k)
    db.flush()
    return {"kind": "keyframe", "keyframe_id": str(k.id)}


def on_stored(db: DB, target: dict[str, Any], run, asset_ids: list[uuid.UUID]) -> None:
    k = db.get(Keyframe, uuid.UUID(target["keyframe_id"]))
    if k is None:
        return
    k.media_id = asset_ids[0] if asset_ids else None
    k.state, k.run_id, k.error = ("ready" if asset_ids else "failed"), run.id, None
    if k.lock_test_id is not None and asset_ids:
        from studio.preproduction.models import LockTest
        t = db.get(LockTest, k.lock_test_id)
        if t is not None:
            t.media_id, t.origin, t.verdict, t.note, t.judged_by, t.judged_at = (
                asset_ids[0], "generated", "pending", None, None, None)
    db.flush()
    events.output_completed("keyframe", k.id)


def sync_states(db: DB, keyframes: list[Keyframe]) -> None:
    """Bring queued/running keyframes up to date with their latest job.

    The worker's `on_stored` may be writing the same row at this moment, so every write here is a
    conditional UPDATE (`... and state in ('queued', 'running')`): when it waits on the worker's row lock,
    Postgres re-checks the condition against the committed row and a stored `ready` is never overwritten.
    A succeeded job whose keyframe is still open (left so by an earlier lost update) is healed to `ready`
    from the run's stored output."""
    open_ = [k for k in keyframes if k.state in ("queued", "running")]
    if not open_:
        return
    rows = db.execute(text(
        "select distinct on (j.input->'target'->>'keyframe_id') j.input->'target'->>'keyframe_id', j.state, j.error, "
        "       (select g.id from generation_runs g where g.job_id = j.id order by g.started_at desc limit 1), "
        "       (select g.output_media_ids[1] from generation_runs g where g.job_id = j.id "
        "        order by g.started_at desc limit 1) "
        "from jobs j where j.input->'target'->>'keyframe_id' = any(:ids) "
        "order by j.input->'target'->>'keyframe_id', j.created_at desc"), {"ids": [str(k.id) for k in open_]}).all()
    by_id = {r[0]: r[1:] for r in rows}
    guard = " where id = :id and state in ('queued', 'running')"
    attempted = []
    for k in open_:
        state, error, run_id, media_id = by_id.get(str(k.id), (None, None, None, None))
        if state == "running" and k.state == "queued":
            db.execute(text("update keyframes set state = 'running'" + guard), {"id": k.id})
        elif state in ("failed", "cancelled"):
            db.execute(text("update keyframes set state = :s, error = :e" + guard),
                       {"id": k.id, "s": state, "e": error})
        elif state == "succeeded" and (k.media_id is not None or media_id is not None):
            db.execute(text("update keyframes set state = 'ready', media_id = coalesce(media_id, :m), "
                            "run_id = coalesce(run_id, :r)" + guard), {"id": k.id, "m": media_id, "r": run_id})
        else:
            continue
        attempted.append(k)
    for k in attempted:  # re-read, whether this write or the worker's won
        db.refresh(k)


def refresh_needs_look(db: DB, keyframes: list[Keyframe]) -> None:
    """Mark keyframes whose lock or chip pack versions moved on; reasons are added, never removed."""
    from studio.preproduction.models import CharacterLock
    if not keyframes:
        return
    pack_versions = dict(db.execute(select(PresetEntry.pack_id, func.max(PresetEntry.pack_version))
                                    .group_by(PresetEntry.pack_id)).all())
    held_cache: dict[str, Any] = {}
    for k in keyframes:
        reasons = list(k.needs_look_reasons or [])
        have = {r.get("key") for r in reasons}
        for lock_id, lv in (k.lock_versions or {}).items():
            asset_id = lv.get("asset_id")
            if not asset_id:
                continue
            if asset_id not in held_cache:
                held_cache[asset_id] = db.scalar(select(CharacterLock).where(
                    CharacterLock.asset_id == uuid.UUID(asset_id), CharacterLock.state == "held"))
            held = held_cache[asset_id]
            if held is not None and str(held.id) != lock_id:
                key = f"lock:{lock_id}:{held.id}"
                if key not in have:
                    reasons.append({"key": key, "kind": "lock", "character": lv.get("character"),
                                    "from_version": lv.get("version"), "to_version": held.n,
                                    "message": f"{lv.get('character')}'s lock is now v{held.n}; this keyframe "
                                               f"used v{lv.get('version')}."})
        for c in k.chips or []:
            now = pack_versions.get(c.get("pack"))
            if now is not None and now != c.get("pack_version"):
                key = f"pack:{c.get('pack')}:{c.get('pack_version')}:{now}"
                if key not in have:
                    have.add(key)
                    reasons.append({"key": key, "kind": "pack", "pack": c.get("pack"),
                                    "from_version": c.get("pack_version"), "to_version": now,
                                    "message": f"Preset pack {c.get('pack')} is now version {now}; this keyframe "
                                               f"used {c.get('pack_version')}."})
        if len(reasons) != len(k.needs_look_reasons or []):
            k.needs_look_reasons, k.needs_look = reasons, True
    db.flush()


def for_shot(db: DB, shot_id: uuid.UUID) -> list[Keyframe]:
    ks = list(db.scalars(select(Keyframe).where(Keyframe.shot_id == shot_id).order_by(Keyframe.n)))
    sync_states(db, ks)
    refresh_needs_look(db, ks)
    return ks


def earlier(db: DB, k: Keyframe) -> list[Keyframe]:
    out, seen = [], {k.id}
    cur = k
    while cur.parent_id is not None and cur.parent_id not in seen:
        cur = db.get(Keyframe, cur.parent_id)
        if cur is None:
            break
        seen.add(cur.id)
        out.append(cur)
    return out


def later(db: DB, k: Keyframe) -> list[Keyframe]:
    out: list[Keyframe] = []
    frontier = [k.id]
    seen = {k.id}
    while frontier:
        kids = list(db.scalars(select(Keyframe).where(Keyframe.parent_id.in_(frontier)).order_by(Keyframe.created_at)))
        kids = [c for c in kids if c.id not in seen]
        seen.update(c.id for c in kids)
        out.extend(kids)
        frontier = [c.id for c in kids]
    return out


def choose(db: DB, shot, k: Keyframe) -> None:
    if k.shot_id != shot.id:
        raise refused("not_this_shot", "That keyframe belongs to another shot.", 404)
    if k.state != "ready" or k.media_id is None:
        raise refused("not_ready", "That keyframe has no picture yet.")
    shot.chosen_keyframe_id = k.id
    shot.updated_at = dt.datetime.now(dt.UTC)
    db.flush()


def register() -> None:
    from studio.generation import runner
    quotes.ACCEPT_HOOKS[PURPOSE] = on_accept
    runner.TARGET_HOOKS["keyframe"] = on_stored
register()
