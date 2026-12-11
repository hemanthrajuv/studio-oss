# SPDX-License-Identifier: AGPL-3.0-or-later
"""Selects: the better seconds of takes A and B, kept in order and cut together into one take
(video-takes spec, "Pair type from the shot").

A pair of a cut-inside shot (`take_pairs.pair_type = 'selects'`) stores ordered ranges in `take_selects`,
each within one of the pair's takes. "Use selects" renders them with ffmpeg (hard cuts, frame-exact at the
first source's frame rate, audio dropped) in a `render.selects` job, into a new take with relation
`selects` whose `ops` keeps the source ranges, so review and the timeline deal with one take while the
ranges stay editable. The source takes are never written to. The run is recorded in `generation_runs` with
provider `local-ffmpeg` and cost 0.

A take-whole pair keeps one whole take: the director chooses it (`video.choose`); nothing is cut.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import pathlib
import tempfile
import time
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset
from studio.generation import events
from studio.generation.models import GenerationRun
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler
from studio.projects.errors import ApiError
from studio.takes import ops, video
from studio.takes.models import Take, TakePair, TakeSelect

KIND = "render.selects"
MAX_RANGES = 24
# lineage the selects take carries from its first source take (what made the pixels it is cut from)
INHERITED = ("tier", "keyframe_id", "motion_prompt_typed", "motion_prompt_sent", "prompt_parts", "chips",
             "references", "seed", "settings", "licence_ack", "prompt_version_id")


def invalid(detail: str, **extra: Any) -> ApiError:
    return ApiError(422, "invalid", detail, **extra)


@dataclasses.dataclass(frozen=True)
class Range:
    take_id: uuid.UUID
    in_s: float
    out_s: float


def pair_takes(db: DB, pair: TakePair) -> dict[uuid.UUID, Take]:
    return {t.id: t for t in db.scalars(select(Take).where(Take.pair_id == pair.id, Take.slot.is_not(None)))}


def stored(db: DB, pair_id: uuid.UUID) -> list[TakeSelect]:
    return list(db.scalars(select(TakeSelect).where(TakeSelect.pair_id == pair_id).order_by(TakeSelect.idx)))


def total_s(rows) -> float:
    return round(sum(float(r.out_s) - float(r.in_s) for r in rows), 4)


def set_selects(db: DB, pair: TakePair, ranges: list[Range]) -> list[TakeSelect]:
    """Replace the pair's selects with `ranges`, in order, each checked against its own take."""
    if pair.pair_type != "selects":
        raise ApiError(409, "take_whole_pair", "This shot keeps one whole take: choose take A or B instead "
                                               "of cutting selects.")
    if not ranges:
        raise invalid("Keep at least one range.")
    if len(ranges) > MAX_RANGES:
        raise invalid(f"Keep at most {MAX_RANGES} ranges.")
    takes = pair_takes(db, pair)
    for i, r in enumerate(ranges):
        t = takes.get(r.take_id)
        if t is None:
            raise invalid(f"Range {i + 1} names a take that is not take A or B of this pair.", index=i)
        if t.state != "ready" or t.duration_s is None:
            raise ApiError(409, "take_not_ready", f"Take {t.slot} has no finished clip yet.", index=i)
        dur = float(t.duration_s)
        if r.in_s < 0 or r.out_s <= r.in_s:
            raise invalid(f"Range {i + 1} must start at 0 s or later and end after it starts.", index=i)
        if r.out_s > dur + 1e-6:
            raise invalid(f"Range {i + 1} must lie within take {t.slot} (0–{dur:g} s).", index=i)
    db.execute(delete(TakeSelect).where(TakeSelect.pair_id == pair.id))
    rows = [TakeSelect(company_id=pair.company_id, pair_id=pair.id, idx=i, take_id=r.take_id,
                       in_s=Decimal(str(round(r.in_s, 4))), out_s=Decimal(str(round(r.out_s, 4))))
            for i, r in enumerate(ranges)]
    db.add_all(rows)
    db.flush()
    return rows


def start_render(db: DB, pair: TakePair, by: uuid.UUID | None) -> tuple[Take, Any]:
    """Queue the render of the pair's stored selects into a new `selects` take."""
    rows = stored(db, pair.id)
    if not rows:
        raise ApiError(409, "no_selects", "Set the ranges to keep first.")
    takes = pair_takes(db, pair)
    first = takes[rows[0].take_id]
    ranges = [{"take_id": str(r.take_id), "slot": takes[r.take_id].slot, "in_s": float(r.in_s),
               "out_s": float(r.out_s)} for r in rows]
    new = Take(company_id=pair.company_id, project_id=pair.project_id, shot_id=pair.shot_id, pair_id=pair.id,
               n=video.next_n(db, pair.shot_id), relation="selects", model_id=video.LOCAL_MODEL,
               provider_id=video.LOCAL_PROVIDER, state="queued", created_by=by,
               ops={"op": "selects", "selects": ranges, "total_s": total_s(rows)},
               **{k: getattr(first, k) for k in INHERITED})
    db.add(new)
    db.flush()
    job = queue.enqueue(db, pair.company_id, KIND, {"take_id": str(new.id), "ranges": ranges},
                        project_id=pair.project_id, created_by=by, max_attempts=1)
    return new, job


# --- ffmpeg ----------------------------------------------------------------------------------------

def cut(sources: list[tuple[pathlib.Path, float, float]], dst: pathlib.Path) -> tuple[ops.OpResult, list[dict]]:
    """Concatenate `(clip, in_s, out_s)` ranges with hard cuts. Each end snaps to its clip's nearest frame;
    every range is scaled to the first clip's size and the output runs at its frame rate."""
    infos = [ops.probe(p) for p, _, _ in sources]
    base = infos[0]
    args = [ops.ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for p, _, _ in sources:
        args += ["-i", str(p)]
    chains, used = [], []
    for i, ((_p, a, b), info) in enumerate(zip(sources, infos, strict=True)):
        start_f, end_f = round(a * info.fps), round(b * info.fps)
        if info.frames:
            end_f = min(end_f, info.frames)
        if end_f - start_f < 1:
            raise ops.OpError(f"range {i + 1} keeps no frame")
        used.append({"in_frame": start_f, "out_frame": end_f, "in_s": round(start_f / info.fps, 4),
                     "out_s": round(end_f / info.fps, 4), "fps": info.fps})
        chains.append(f"[{i}:v]trim=start_frame={start_f}:end_frame={end_f},setpts=PTS-STARTPTS,"
                      f"scale={base.width}:{base.height}:flags=lanczos,setsar=1,fps={ops._fps_arg(base.fps)}[v{i}]")
    joined = "".join(f"[v{i}]" for i in range(len(sources)))
    graph = ";".join(chains) + f";{joined}concat=n={len(sources)}:v=1:a=0[out]"
    dst.parent.mkdir(parents=True, exist_ok=True)
    ops._run(args + ["-filter_complex", graph, "-map", "[out]", "-an", "-r", ops._fps_arg(base.fps),
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                     "-movflags", "+faststart", str(dst)])
    out = ops.probe(dst)
    return ops.OpResult("selects", {"op": "selects"}, out), used


# --- the job ---------------------------------------------------------------------------------------

@dataclasses.dataclass
class _Loaded:
    take_id: uuid.UUID
    project_id: uuid.UUID
    run_id: uuid.UUID
    keys: list[str]


def _load(ctx: JobContext) -> _Loaded:
    take_id = uuid.UUID(ctx.input["take_id"])
    ranges = ctx.input["ranges"]
    with tenant_session(ctx.company_id) as db:
        new = db.get(Take, take_id)
        if new is None:
            raise LookupError("the take to make is gone")
        keys = []
        for r in ranges:
            src = db.get(Take, uuid.UUID(r["take_id"]))
            asset = db.get(Asset, src.media_id) if src and src.media_id else None
            if asset is None:
                raise LookupError(f"take {r.get('slot')}'s video is gone")
            keys.append(asset.key)
        run = GenerationRun(company_id=ctx.company_id, project_id=new.project_id, job_id=ctx.id,
                            created_by=ctx.job.created_by, provider_id=video.LOCAL_PROVIDER,
                            model_id=video.LOCAL_MODEL, operation="video.selects",
                            request={"pair_id": str(new.pair_id), "ranges": ranges},
                            target={"kind": "take", "id": str(new.id)}, cost_usd=Decimal(0), charged=False)
        db.add(run)
        new.state = "running"
        db.flush()
        return _Loaded(new.id, new.project_id, run.id, keys)


def _finish(ctx: JobContext, ld: _Loaded, *, error: str | None = None, result: ops.OpResult | None = None,
            used: list[dict] | None = None, media_id: uuid.UUID | None = None, wall_s: float = 0.0) -> None:
    with tenant_session(ctx.company_id) as db:
        new = db.get(Take, ld.take_id)
        run = db.get(GenerationRun, ld.run_id)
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
        selects = [{**r, "frames": u} for r, u in zip((new.ops or {}).get("selects") or [], used or [], strict=False)]
        new.ops = {**(new.ops or {}), "selects": selects}


@handler(KIND, pool="render", max_attempts=1)
def selects_job(ctx: JobContext) -> dict:
    from studio.media.store import get_store
    ld = _load(ctx)
    store = get_store()
    started = time.monotonic()
    ranges = ctx.input["ranges"]
    with tempfile.TemporaryDirectory(prefix="selects-") as tmp:
        srcs: list[tuple[pathlib.Path, float, float]] = []
        local: dict[str, pathlib.Path] = {}
        for i, (key, r) in enumerate(zip(ld.keys, ranges, strict=True)):
            if key not in local:
                p = store.local_path(key)
                if p is None or not pathlib.Path(p).is_file():
                    p = pathlib.Path(tmp) / f"src{i}.mp4"
                    p.write_bytes(store.get(key))
                local[key] = pathlib.Path(p)
            srcs.append((local[key], float(r["in_s"]), float(r["out_s"])))
        dst = pathlib.Path(tmp) / "selects.mp4"
        try:
            result, used = cut(srcs, dst)
        except (ops.OpError, ops.FfmpegError) as e:
            _finish(ctx, ld, error=str(e), wall_s=time.monotonic() - started)
            queue.fail(dataclasses.replace(ctx.job, max_attempts=ctx.job.attempt), str(e))
            raise Cancelled() from e
        data = dst.read_bytes()
    asset_id = uuid.uuid4()
    key = f"{ctx.company_id}/{ld.project_id}/{asset_id}"
    store.put(key, data, "video/mp4")
    try:
        with tenant_session(ctx.company_id) as db:
            db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=ld.project_id, key=key,
                         filename="selects.mp4", content_type="video/mp4", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), created_by=ctx.job.created_by))
        _finish(ctx, ld, result=result, used=used, media_id=asset_id, wall_s=time.monotonic() - started)
    except Exception:
        store.delete(key)
        raise
    events.output_completed("take", ld.take_id)
    return {"take_id": str(ld.take_id), "media_id": str(asset_id), "run_id": str(ld.run_id)}
