# SPDX-License-Identifier: AGPL-3.0-or-later
"""Salvage on a take: the menu (ladder, costs, flip blocks) and the free rungs as `render.salvage` jobs.

Retrim, punch-in and flip never touch a provider or a quote (salvage spec, "Free rungs run without a
quote"). Each makes a new take (relation = the op, parent = the source take) and one `render.salvage`
job in the render pool, which runs the ffmpeg op, stores the clip as project media and writes a
`generation_runs` row with provider `local-ffmpeg` and cost 0, so the trace of every take stays complete.
The source take and its file are never written to.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import logging
import pathlib
import tempfile
import time
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset
from studio.generation import events
from studio.generation.models import GenerationRun
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler
from studio.projects.errors import ApiError
from studio.takes import continuity, ladder, ops
from studio.takes.models import Take

log = logging.getLogger("studio.takes.salvage")

KIND = "render.salvage"
FREE_OPS = ("retrim", "punch_in", "flip")
PROVIDER = "local-ffmpeg"
MODEL = "ffmpeg"
# lineage the derived take inherits from its source: what made the pixels it is cut from
INHERITED = ("tier", "keyframe_id", "motion_prompt_typed", "motion_prompt_sent", "prompt_parts", "chips",
             "references", "seed", "settings", "licence_ack", "prompt_version_id")


def conflict(error: str, detail: str, **extra: Any) -> ApiError:
    return ApiError(409, error, detail, **extra)


def invalid(detail: str) -> ApiError:
    return ApiError(422, "invalid", detail)


def flip_blocks(db: DB, shot: Any) -> list[continuity.Block]:
    return continuity.flip_blocks(*continuity.gather(db, shot))


def menu(db: DB, take: Take, shot: Any, packs_root: pathlib.Path | str | None = None) -> ladder.Ladder:
    """The salvage options for `take` in ladder order, with costs and flip's continuity blocks."""
    blocks = {"flip": [b.as_dict() for b in flip_blocks(db, shot)]}
    return ladder.ladder(root=packs_root, blocks=blocks)


def next_n(db: DB, shot_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.max(Take.n), 0)).where(Take.shot_id == shot_id)) or 0) + 1


def check_params(op: str, params: dict[str, Any], take: Take) -> dict[str, Any]:
    """Validate an op's parameters against the take before queueing (the job checks again on the file)."""
    dur = float(take.duration_s) if take.duration_s is not None else None
    if op == "retrim":
        a, b = float(params["in_s"]), float(params["out_s"])
        if a < 0 or b <= a:
            raise invalid("The range must start at 0 s or later and end after it starts.")
        if dur is not None and b > dur + 1e-6:
            raise invalid(f"The range must lie within the take (0–{dur:g} s).")
        return {"in_s": a, "out_s": b}
    if op == "punch_in":
        s, cx, cy = float(params["scale"]), float(params.get("cx", 0.5)), float(params.get("cy", 0.5))
        try:
            if take.width and take.height:
                ops.punch_crop(int(take.width), int(take.height), s, cx, cy)
            else:
                ops.punch_crop(1920, 1080, s, cx, cy)
        except ops.OpError as e:
            raise invalid(str(e)) from e
        return {"scale": s, "cx": cx, "cy": cy}
    if op == "flip":
        return {}
    raise invalid(f"Unknown salvage op {op!r}.")


def start(db: DB, *, take: Take, shot: Any, op: str, params: dict[str, Any], by: uuid.UUID | None,
          delivery_height: int = ops.DEFAULT_DELIVERY_HEIGHT) -> tuple[Take, Any]:
    """Queue a free salvage op on `take`: the derived take (queued) and its job."""
    if op not in FREE_OPS:
        raise invalid(f"{op} is not a free salvage op.")
    if take.state != "ready" or take.media_id is None:
        raise conflict("take_not_ready", "This take has no finished video to salvage yet.")
    clean = check_params(op, params, take)
    if op == "flip":
        blocks = flip_blocks(db, shot)
        if blocks:
            raise conflict("flip_blocked", "Flip is blocked: " + "; ".join(b.reason for b in blocks) + ".",
                           blocks=[b.as_dict() for b in blocks])
    new = Take(company_id=take.company_id, project_id=take.project_id, shot_id=take.shot_id,
               n=next_n(db, take.shot_id), relation=op, parent_take_id=take.id, model_id=MODEL,
               provider_id=PROVIDER, ops={"op": op, "requested": clean}, state="queued", created_by=by,
               **{k: getattr(take, k) for k in INHERITED})
    db.add(new)
    db.flush()
    job = queue.enqueue(db, take.company_id, KIND,
                        {"take_id": str(new.id), "op": op, "params": clean, "delivery_height": delivery_height},
                        project_id=take.project_id, created_by=by, max_attempts=1)
    return new, job


# --- insert, re-seed and re-roll (4.4) --------------------------------------------------------------

INSERT_MIN_S = 0.2
INSERT_MAX_S = 10.0


def _ready(take: Take) -> None:
    if take.state != "ready" or take.media_id is None:
        raise conflict("take_not_ready", f"Take {take.n}{take.slot or ''} has no finished video yet.")


def _insert_code(db: DB, project_id: uuid.UUID, code: str) -> str:
    from studio.preproduction.models import Shot
    taken = set(db.scalars(select(Shot.code).where(Shot.project_id == project_id,
                                                    Shot.code.like(f"{code}-ins%"))))
    n = 1
    while f"{code}-ins{n}" in taken:
        n += 1
    return f"{code}-ins{n}"


def insert_shot(db: DB, auth: Any, *, take: Take, shot: Any, project: Any, in_s: float, out_s: float,
                action: str) -> Any:
    """Cover `in_s`..`out_s` of `take` with a new planned shot `{code}-ins{n}` placed right after `shot` in
    its scene, linked to the take and the range. The new shot is a take-whole shot with no keyframe:
    it goes through the normal keyframe and take path, each quoted when it is generated."""
    from studio.preproduction import shotlist
    _ready(take)
    action = (action or "").strip()
    if not action:
        raise invalid("Say what the insert shows (for example \"gloved hand on the lamp\").")
    dur = float(take.duration_s) if take.duration_s is not None else None
    if in_s < 0 or out_s <= in_s:
        raise invalid("The covered range must start at 0 s or later and end after it starts.")
    if dur is not None and out_s > dur + 1e-6:
        raise invalid(f"The covered range must lie within the take (0–{dur:g} s).")
    covered = round(out_s - in_s, 3)
    if not INSERT_MIN_S <= covered <= INSERT_MAX_S:
        raise invalid(f"An insert covers {INSERT_MIN_S:g}–{INSERT_MAX_S:g} s.")
    if shot.archived_at is not None:
        raise conflict("archived", f"{shot.code} is archived.")
    shotlist._make_room(db, auth, shot, 1)
    new = shotlist.new_shot(
        db, project, auth.user.id, code=_insert_code(db, project.id, shot.code),
        scene_element_id=shot.scene_element_id, beat_key=shot.beat_key, position=shot.position + 1,
        fields={"action": action, "seconds": covered, "light": shot.light, "lens_mm": shot.lens_mm,
                "pair_type": "take_whole", "keyframe_origin": "new"})
    rng = {"take_id": str(take.id), "in_s": round(in_s, 3), "out_s": round(out_s, 3), "seconds": covered}
    db.execute(text("update shots set insert_for_take_id = :t, insert_range = cast(:r as jsonb) where id = :s"),
               {"t": take.id, "r": json.dumps(rng), "s": new.id})
    db.flush()
    return new


def insert_info(db: DB, shot_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(text("select insert_for_take_id, insert_range from shots where id = :s"), {"s": shot_id}).one()
    return {"insert_for_take_id": row.insert_for_take_id, "insert_range": row.insert_range}


def reseed_frame(db: DB, *, take: Take, shot: Any, t: float, by: uuid.UUID | None):
    """Step 1 of re-seed: queue the frame at `t` of `take` as a new keyframe of the same shot (the frame job,
    free). Returns (keyframe, job)."""
    from studio.takes import video
    _ready(take)
    return video.start_frame(db, take, shot, t=t, by=by)


def reseed_keyframe(db: DB, *, take: Take, shot: Any, keyframe_id: uuid.UUID):
    """The frame keyframe step 2 quotes from: one of this take's frames, of the same shot, with a picture."""
    from studio.generation.models import Keyframe
    from studio.takes import video
    k = db.get(Keyframe, keyframe_id)
    if k is None or k.project_id != take.project_id:
        raise ApiError(404, "not_found", "No such keyframe.")
    if k.shot_id != shot.id or video.source_take_id(db, k.id) != take.id:
        raise conflict("not_this_take", f"Keyframe v{k.n} is not a frame of take {take.n}{take.slot or ''}.")
    if k.state != "ready" or k.media_id is None:
        raise conflict("keyframe_not_ready", f"Keyframe v{k.n} is still being taken from the video.",
                       keyframe_id=str(k.id), state=k.state)
    return k


def reroll_keyframe(db: DB, *, take: Take):
    """The keyframe a re-roll starts from: the one the take was animated from."""
    from studio.generation.models import Keyframe
    _ready(take)
    k = db.get(Keyframe, take.keyframe_id) if take.keyframe_id else None
    if k is None:
        raise conflict("no_keyframe", f"Take {take.n}{take.slot or ''} has no keyframe to re-roll from.")
    return k


# --- the job ---------------------------------------------------------------------------------------

@dataclasses.dataclass
class _Loaded:
    take_id: uuid.UUID
    project_id: uuid.UUID
    run_id: uuid.UUID
    key: str
    filename: str


def _load(ctx: JobContext) -> _Loaded:
    take_id = uuid.UUID(ctx.input["take_id"])
    with tenant_session(ctx.company_id) as db:
        new = db.get(Take, take_id)
        if new is None or new.parent_take_id is None:
            raise LookupError("the take to make is gone")
        parent = db.get(Take, new.parent_take_id)
        asset = db.get(Asset, parent.media_id) if parent and parent.media_id else None
        if asset is None:
            raise LookupError("the source take's video is gone")
        run = GenerationRun(company_id=ctx.company_id, project_id=new.project_id, job_id=ctx.id,
                            created_by=ctx.job.created_by, provider_id=PROVIDER, model_id=MODEL,
                            operation=f"video.{ctx.input['op']}",
                            request={"source_take_id": str(parent.id), "source_media_id": str(asset.id),
                                     "op": ctx.input["op"], "params": ctx.input.get("params") or {}},
                            target={"kind": "take", "id": str(new.id)}, cost_usd=Decimal(0), charged=False)
        db.add(run)
        new.state = "running"
        db.flush()
        return _Loaded(new.id, new.project_id, run.id, asset.key, asset.filename)


def _finish(ctx: JobContext, loaded: _Loaded, *, error: str | None = None, result: ops.OpResult | None = None,
            media_id: uuid.UUID | None = None, wall_s: float = 0.0) -> None:
    with tenant_session(ctx.company_id) as db:
        new = db.get(Take, loaded.take_id)
        run = db.get(GenerationRun, loaded.run_id)
        run.finished_at, run.wall_s = dt.datetime.now(dt.UTC), Decimal(str(round(wall_s, 3)))
        new.run_id = run.id
        if error is not None:
            run.state, run.error = "failed", error
            new.state, new.error = "failed", error
            return
        assert result is not None and media_id is not None
        run.state, run.output_media_ids = "succeeded", [media_id]
        info = result.info
        new.media_id, new.state = media_id, "ready"
        new.duration_s, new.fps = Decimal(str(info.duration_s)), Decimal(str(info.fps))
        new.width, new.height = info.width, info.height
        new.ops = {**result.ops, "source_take_id": str(new.parent_take_id)}
        new.warnings = list(result.warnings)


@handler(KIND, pool="render", max_attempts=1)
def salvage_job(ctx: JobContext) -> dict:
    from studio.media.store import get_store
    op, params = ctx.input["op"], ctx.input.get("params") or {}
    loaded = _load(ctx)
    store = get_store()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="salvage-") as tmp:
        src = store.local_path(loaded.key)
        if src is None or not pathlib.Path(src).is_file():
            src = pathlib.Path(tmp) / "source.mp4"
            src.write_bytes(store.get(loaded.key))
        dst = pathlib.Path(tmp) / "out.mp4"
        try:
            if op == "retrim":
                result = ops.retrim(src, dst, params["in_s"], params["out_s"])
            elif op == "punch_in":
                result = ops.punch_in(src, dst, params["scale"], params.get("cx", 0.5), params.get("cy", 0.5),
                                      delivery_height=int(ctx.input.get("delivery_height") or ops.DEFAULT_DELIVERY_HEIGHT))
            elif op == "flip":
                result = ops.flip(src, dst)
            else:
                raise ops.OpError(f"unknown salvage op {op!r}")
        except (ops.OpError, ops.FfmpegError) as e:
            _finish(ctx, loaded, error=str(e), wall_s=time.monotonic() - started)
            queue.fail(dataclasses.replace(ctx.job, max_attempts=ctx.job.attempt), str(e))
            raise Cancelled() from e
        data = dst.read_bytes()
    asset_id = uuid.uuid4()
    key = f"{ctx.company_id}/{loaded.project_id}/{asset_id}"
    store.put(key, data, "video/mp4")
    try:
        with tenant_session(ctx.company_id) as db:
            stem = pathlib.Path(loaded.filename).stem or "take"
            db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=loaded.project_id, key=key,
                         filename=f"{stem}-{op.replace('_', '-')}.mp4"[:255], content_type="video/mp4",
                         size=len(data), sha256=hashlib.sha256(data).hexdigest(), created_by=ctx.job.created_by))
        _finish(ctx, loaded, result=result, media_id=asset_id, wall_s=time.monotonic() - started)
    except Exception:
        store.delete(key)
        raise
    events.output_completed("take", loaded.take_id)
    return {"take_id": str(loaded.take_id), "media_id": str(asset_id), "run_id": str(loaded.run_id),
            "warnings": list(result.warnings)}
