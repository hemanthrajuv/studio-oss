# SPDX-License-Identifier: AGPL-3.0-or-later
"""Proxies and renders (timeline spec, "Render a timeline version"; design, "Proxies", "Render").

`media.proxy` (render pool): for a take's or audio clip's media, a 540p H.264 proxy at the project's frame
rate (keyframe every 12 frames), a thumbnail sprite (one frame a second) and a waveform (peaks, 100 a
second), with the source's length in frames at that rate. Queued when a take is approved (review's
`verdict_recorded`) and when a source without proxies is put on a timeline (an uploaded asset or an audio
clip is used by being placed). A source that already has its proxies at that rate is skipped.

`timeline.render` (render pool): one timeline version to a file. Sources are fetched (previews use the
540p proxies when they exist), the audio is mixed, measured and normalised to the preset's loudness, the
video graph is encoded to a temp file with ffmpeg's progress turned into job progress, the result is
measured (`ebur128`) and only then stored as an asset. A source that cannot be read fails the render with
an error naming the clip, and nothing is stored. The `renders` row keeps the settings, the ffmpeg command,
the measurements and each clip's source (render lineage).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import pathlib
import shlex
import subprocess
import tempfile
import time
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset, Project
from studio.delivery import presets
from studio.edit import doc, ffmpeg, timelines
from studio.edit.models import MediaProxy, Render, Timeline, TimelineVersion
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler
from studio.projects.errors import ApiError
from studio.takes import ops

PROXY_KIND = "media.proxy"
RENDER_KIND = "timeline.render"
DELIVERY_KIND = "delivery.render"
PROXY_HEIGHT = 540
WAVE_RATE = 100
RENDER_TIMEOUT_S = 3 * 3600
PURPOSES = ("preview", "master", "delivery")


class RenderFailed(Exception):
    """A render that cannot succeed (missing source, ffmpeg error); shown to the person as is. Never
    retried: the same inputs fail the same way."""
    no_retry = True


# --- lineage and settings ------------------------------------------------------------------------------

def lineage(db: DB, tl: doc.Timeline) -> list[dict[str, Any]]:
    """Each clip's source: track, clip, shot code, take (number, model) or audio clip / asset, ranges."""
    from studio.preproduction.models import Shot
    from studio.takes.models import AudioClip, Take
    out = []
    for t, c in tl.clips():
        row: dict[str, Any] = {"track": t.id, "kind": t.kind, "clip_id": c.id, "at": c.at, "src_in": c.src_in,
                               "src_out": c.src_out, "source": c.source.model_dump(mode="json")}
        if c.source.type == "take":
            tk = db.get(Take, c.source.take_id)
            if tk is not None:
                shot = db.get(Shot, tk.shot_id)
                row.update(take_id=str(tk.id), take_n=tk.n, take_slot=tk.slot, relation=tk.relation,
                           model_id=tk.model_id, provider_id=tk.provider_id,
                           shot_id=str(tk.shot_id), shot_code=shot.code if shot else None,
                           asset_id=str(tk.media_id) if tk.media_id else None)
        elif c.source.type == "audio_clip":
            a = db.get(AudioClip, c.source.clip_id)
            if a is not None:
                row.update(audio_clip_id=str(a.id), audio_kind=a.kind, model_id=a.model_id,
                           asset_id=str(a.media_id) if a.media_id else None)
        else:
            row["asset_id"] = str(c.source.asset_id)
        if c.grade is not None:
            row["grade"] = c.grade.model_dump(mode="json")
        out.append(row)
    return out


def output_for(tl: doc.Timeline, preset: dict[str, Any], purpose: str,
               reframe: dict[str, Any] | None = None) -> dict[str, Any]:
    """The concrete output (size, rate, aspect, codecs, loudness) of a render."""
    s = preset["settings"]
    fps = tuple(s["fps"]) if s.get("fps") else tl.fps
    if purpose == "preview":
        h = min(int(s.get("height") or 720), tl.height)
        h -= h % 2
        w = ffmpeg.even(tl.width * h / tl.height)
    elif s.get("width") and s.get("height"):
        w, h = int(s["width"]), int(s["height"])
    else:
        w, h = tl.width, tl.height
    reframe = reframe or {}
    aspect = reframe.get("mode") or s.get("aspect") or "pad"
    x_center = float(reframe.get("x_center", 0.5))
    return {"width": w, "height": h, "fps": list(fps), "aspect": aspect, "x_center": min(max(x_center, 0.0), 1.0),
            "video": s["video"], "audio": s["audio"], "container": s.get("container", "mp4"),
            "loudness": s.get("loudness")}


def start(db: DB, auth: Any, project: Project, t: Timeline, v: TimelineVersion, purpose: str, *,
          preset_key: str | None = None, reframe: dict[str, Any] | None = None) -> Render:
    """A queued render of version `v` and its job."""
    if purpose not in PURPOSES:
        raise ApiError(422, "bad_purpose", f"A render is one of {', '.join(PURPOSES)}.")
    tl = doc.parse(v.doc)
    key = preset_key or ("review_proxy" if purpose == "preview" else "master")
    preset = presets.resolve(db, key)
    if preset is None:
        raise ApiError(422, "unknown_preset", f"There is no delivery preset {key!r}.")
    out = output_for(tl, preset, purpose, reframe)
    by = auth.user_id if auth is not None else None
    r = Render(company_id=project.company_id, project_id=project.id, timeline_id=t.id, timeline_version_id=v.id,
               version=v.version, purpose=purpose, preset_key=key,
               settings={"preset": preset, "output": out, "reframe": reframe or {}},
               clips=lineage(db, tl), created_by=by)
    db.add(r)
    db.flush()
    kind = DELIVERY_KIND if purpose == "delivery" else RENDER_KIND
    job = queue.enqueue(db, project.company_id, kind, {"render_id": str(r.id)}, project_id=project.id,
                        created_by=by, max_attempts=1)
    r.job_id = job.id
    db.flush()
    return r


# --- fetching sources ----------------------------------------------------------------------------------

@dataclasses.dataclass
class _Loaded:
    render_id: uuid.UUID
    project_id: uuid.UUID
    tl: doc.Timeline
    output: dict[str, Any]
    purpose: str
    keys: dict[str, str]  # clip id -> object key
    luts: dict[str, str]  # clip id -> LUT object key


def _clip_key(db: DB, c: doc.Clip, fps: tuple[int, int], prefer_proxy: bool) -> str | None:
    from studio.takes.models import AudioClip, Take
    s = c.source
    if s.type == "take":
        t = db.get(Take, s.take_id)
        media_id = t.media_id if t else None
    elif s.type == "audio_clip":
        a = db.get(AudioClip, s.clip_id)
        media_id = a.media_id if a else None
    else:
        media_id = s.asset_id
    if media_id is None:
        return None
    if prefer_proxy and s.type == "take":
        p = db.scalar(select(MediaProxy).where(MediaProxy.asset_id == media_id, MediaProxy.kind == "proxy540"))
        if p is not None and p.asset_ref is not None and p.fps is not None \
                and abs(float(p.fps) - fps[0] / fps[1]) < 1e-3:
            pa = db.get(Asset, p.asset_ref)
            if pa is not None:
                return pa.key
    a = db.get(Asset, media_id)
    return a.key if a else None


def _load(ctx: JobContext) -> _Loaded:
    rid = uuid.UUID(ctx.input["render_id"])
    with tenant_session(ctx.company_id) as db:
        r = db.get(Render, rid)
        if r is None:
            raise LookupError("the render is gone")
        v = db.get(TimelineVersion, r.timeline_version_id)
        tl = doc.parse(v.doc)
        keys, luts, missing = {}, {}, None
        for _, c in tl.clips():
            k = _clip_key(db, c, tl.fps, prefer_proxy=r.purpose == "preview")
            if k is None and missing is None:
                missing = c.id
            elif k is not None:
                keys[c.id] = k
            if c.grade is not None and c.grade.lut_asset_id is not None:
                la = db.get(Asset, c.grade.lut_asset_id)
                if la is not None:
                    luts[c.id] = la.key
        r.state = "running"
        r.error = None
        loaded = _Loaded(r.id, r.project_id, tl, r.settings["output"], r.purpose, keys, luts)
    if missing is not None:
        raise RenderFailed(f"Clip {missing}'s source media is missing.")
    return loaded


def _fetch(store, key: str, dst: pathlib.Path, what: str, *, copy: bool = False) -> pathlib.Path:
    """The object as a local file: the store's own file when it has one, else (or with `copy`) `dst`. LUTs are
    copied: lut3d picks its parser from the extension, and filter options take only Studio's own paths."""
    p = store.local_path(key)
    if not copy and p is not None and pathlib.Path(p).is_file():
        return pathlib.Path(p)
    try:
        dst.write_bytes(store.get(key))
    except Exception as e:  # noqa: BLE001 - any storage failure means the source cannot be read
        raise RenderFailed(f"{what} cannot be read ({type(e).__name__}).") from e
    return dst


def _ffmpeg_progress(ctx: JobContext, argv: list[str], total_frames: int) -> None:
    """Run ffmpeg with `-progress pipe:1`, turning its frame count into job progress."""
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    last = 0.0
    started = time.monotonic()
    try:
        assert p.stdout is not None
        for line in p.stdout:
            if line.startswith("frame="):
                try:
                    frame = int(line.split("=", 1)[1])
                except ValueError:
                    continue
                now = time.monotonic()
                if now - last >= 0.5 and total_frames:
                    last = now
                    pct = min(99, int(frame * 100 / total_frames))
                    ctx.progress(f"Rendering {pct}%", percent=pct, frame=frame, frames=total_frames)
            if ctx.cancelled():
                p.kill()
                raise Cancelled()
            if time.monotonic() - started > RENDER_TIMEOUT_S:
                p.kill()
                raise RenderFailed("ffmpeg took too long.")
        p.wait(timeout=60)
        err = p.stderr.read() if p.stderr else ""
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode != 0:
        tail = " | ".join(err.strip().splitlines()[-4:])
        raise RenderFailed(f"ffmpeg failed: {tail}")


def _run(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise RenderFailed("ffmpeg took too long.") from e
    if p.returncode != 0:
        raise RenderFailed("ffmpeg failed: " + " | ".join(p.stderr.strip().splitlines()[-4:]))
    return p


@dataclasses.dataclass
class Result:
    path: pathlib.Path
    argv: list[str]
    frames: int
    lufs_i: float | None
    true_peak: float | None
    silent: bool


def render_files(ctx: JobContext | None, tl: doc.Timeline, paths: dict[str, pathlib.Path], out_spec: dict[str, Any],
                 tmp: pathlib.Path, luts: dict[str, pathlib.Path] | None = None) -> Result:
    """The three ffmpeg steps over local files (also used by delivery renders and tests)."""
    out = ffmpeg.Output(width=int(out_spec["width"]), height=int(out_spec["height"]), fps=tuple(out_spec["fps"]),
                        aspect=out_spec.get("aspect", "pad"), x_center=float(out_spec.get("x_center", 0.5)),
                        video=out_spec["video"], audio=out_spec["audio"], container=out_spec.get("container", "mp4"),
                        loudness=out_spec.get("loudness"),
                        x264_preset="veryfast" if out_spec.get("purpose") == "preview" else "fast")
    mix = tmp / "mix.wav"
    if ctx is not None:
        ctx.progress("Mixing sound")
    _run(ffmpeg.mix_argv(tl, paths, mix))
    measured, silent = None, True
    if out.loudness:
        p = _run(ffmpeg.loudnorm_measure_argv(mix, out.loudness))
        m = ffmpeg.parse_loudnorm(p.stderr)
        silent = ffmpeg.is_silent(m)
        measured = None if silent else m
    dst = tmp / f"render.{out.container}"
    argv = ffmpeg.final_argv(tl, paths, mix, out, dst, luts=luts, measured=measured, progress=ctx is not None)
    if ctx is not None:
        _ffmpeg_progress(ctx, argv, ffmpeg._out_frames(tl, out))
    else:
        _run(argv, timeout=RENDER_TIMEOUT_S)
    info = ops.probe(dst)
    lufs, tp = ffmpeg.parse_ebur128(_run(ffmpeg.ebur128_argv(dst)).stderr)
    silent = silent or lufs is None
    return Result(dst, argv, info.frames, None if silent else lufs, None if silent else tp, silent)


def _fail(ctx: JobContext, render_id: uuid.UUID, message: str) -> RenderFailed:
    """Mark the render failed (nothing stored); the caller raises the result so the job fails too."""
    with tenant_session(ctx.company_id) as db:
        r = db.get(Render, render_id)
        if r is not None:
            r.state, r.error, r.finished_at = "failed", message, dt.datetime.now(dt.UTC)
    return RenderFailed(message)


def store_result(company_id: uuid.UUID, project_id: uuid.UUID, res: Result, filename: str,
                 by: uuid.UUID | None) -> uuid.UUID:
    from studio.media.store import get_store
    data = res.path.read_bytes()
    asset_id = uuid.uuid4()
    key = f"{company_id}/{project_id}/{asset_id}"
    ctype = "video/quicktime" if res.path.suffix == ".mov" else "video/mp4"
    get_store().put(key, data, ctype)
    with tenant_session(company_id) as db:
        db.add(Asset(id=asset_id, company_id=company_id, project_id=project_id, key=key, filename=filename,
                     content_type=ctype, size=len(data), sha256=hashlib.sha256(data).hexdigest(), created_by=by))
    return asset_id


@handler(RENDER_KIND, pool="render", max_attempts=1)
def render_job(ctx: JobContext) -> dict:
    from studio.media.store import get_store
    rid = uuid.UUID(ctx.input["render_id"])
    try:
        ld = _load(ctx)
    except RenderFailed as e:
        raise _fail(ctx, rid, str(e)) from None
    store = get_store()
    with tempfile.TemporaryDirectory(prefix="render-") as tmpdir:
        tmp = pathlib.Path(tmpdir)
        paths: dict[str, pathlib.Path] = {}
        luts: dict[str, pathlib.Path] = {}
        try:
            by_key: dict[str, pathlib.Path] = {}
            for i, (cid, key) in enumerate(sorted(ld.keys.items())):
                if key not in by_key:
                    by_key[key] = _fetch(store, key, tmp / f"src{i}", f"Clip {cid}'s source media")
                paths[cid] = by_key[key]
            for i, (cid, key) in enumerate(sorted(ld.luts.items())):
                luts[cid] = _fetch(store, key, tmp / f"lut{i}.cube", f"Clip {cid}'s LUT", copy=True)
            for cid, p in paths.items():
                if not p.is_file() or p.stat().st_size == 0:
                    raise RenderFailed(f"Clip {cid}'s source media cannot be read.")
            res = render_files(ctx, ld.tl, paths, {**ld.output, "purpose": ld.purpose}, tmp, luts)
        except (RenderFailed, ops.FfmpegError) as e:
            raise _fail(ctx, rid, _name_clip(str(e), ld.tl, paths)) from None
        with tenant_session(ctx.company_id) as db:
            r = db.get(Render, rid)
            name = f"timeline-v{r.version}-{r.purpose}{res.path.suffix}"
        asset_id = store_result(ctx.company_id, ld.project_id, res, name, ctx.job.created_by)
    with tenant_session(ctx.company_id) as db:
        r = db.get(Render, rid)
        r.state, r.asset_id, r.duration_frames = "ready", asset_id, res.frames
        r.lufs_i = Decimal(str(round(res.lufs_i, 2))) if res.lufs_i is not None else None
        r.true_peak_db = Decimal(str(round(res.true_peak, 2))) if res.true_peak is not None else None
        r.silent = res.silent
        r.ffmpeg_cmd = shlex.join(res.argv)
        r.finished_at = dt.datetime.now(dt.UTC)
    ctx.progress("Render ready", percent=100)
    return {"render_id": str(rid), "asset_id": str(asset_id), "frames": res.frames,
            "lufs_i": res.lufs_i, "true_peak_db": res.true_peak, "silent": res.silent}


@handler(DELIVERY_KIND, pool="render", max_attempts=1)
def delivery_render_job(ctx: JobContext) -> dict:
    """One delivery output: the same render, to the preset's size, reframe and loudness."""
    return render_job(ctx)


def _name_clip(message: str, tl: doc.Timeline, paths: dict[str, pathlib.Path]) -> str:
    """ffmpeg names an input file; say which clip that is instead."""
    if "Clip " in message:
        return message
    for cid, p in paths.items():
        if str(p) in message:
            return f"Clip {cid}'s source media cannot be read: {message}"
    return message


# --- proxies -------------------------------------------------------------------------------------------

def want_proxy(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, asset_id: uuid.UUID, fps: tuple[int, int],
               by: uuid.UUID | None = None) -> bool:
    """Queue `media.proxy` for an asset unless it has its proxy at this rate (or one is queued)."""
    p = db.scalar(select(MediaProxy).where(MediaProxy.asset_id == asset_id, MediaProxy.kind.in_(("proxy540", "waveform"))))
    if p is not None and p.fps is not None and abs(float(p.fps) - fps[0] / fps[1]) < 1e-3:
        return False
    from studio.db.models import Job
    pending = db.scalar(select(Job.id).where(Job.kind == PROXY_KIND, Job.state.in_(("queued", "running")),
                                             Job.input["asset_id"].astext == str(asset_id)).limit(1))
    if pending is not None:
        return False
    queue.enqueue(db, company_id, PROXY_KIND, {"asset_id": str(asset_id), "fps": list(fps)}, project_id=project_id,
                  created_by=by)
    return True


def want_proxies_for(db: DB, project: Project, tl: doc.Timeline, by: uuid.UUID | None = None) -> int:
    """Proxies for every source of a timeline that has none yet."""
    from studio.takes.models import AudioClip, Take
    n, seen = 0, set()
    for _, c in tl.clips():
        s = c.source
        media = None
        if s.type == "take":
            t = db.get(Take, s.take_id)
            media = t.media_id if t else None
        elif s.type == "audio_clip":
            a = db.get(AudioClip, s.clip_id)
            media = a.media_id if a else None
        else:
            media = s.asset_id
        if media is not None and media not in seen:
            seen.add(media)
            n += want_proxy(db, project.company_id, project.id, media, tl.fps, by)
    return n


def _has_video(path: pathlib.Path) -> bool:
    out = subprocess.run([ops.ffprobe_bin(), "-v", "error", *ffmpeg.INPUT_GUARD, "-select_streams", "v:0", "-show_entries",
                          "stream=codec_type", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                         timeout=60).stdout
    return "video" in out


def _waveform(path: pathlib.Path) -> list[float]:
    import numpy as np
    raw = subprocess.run([ops.ffmpeg_bin(), "-nostdin", "-loglevel", "error", *ffmpeg.input_args(path), "-vn", "-ac", "1",
                          "-ar", "8000", "-f", "s16le", "-"], capture_output=True, timeout=300).stdout
    if not raw:
        return []
    y = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    step = 8000 // WAVE_RATE
    n = len(y) // step
    if n == 0:
        return [round(float(np.abs(y).max()), 4)]
    return [round(float(v), 4) for v in np.abs(y[: n * step]).reshape(n, step).max(axis=1)]


def make_proxies(src: pathlib.Path, tmp: pathlib.Path, fps: tuple[int, int]) -> dict[str, Any]:
    """Files and facts for one source: proxy540.mp4, thumbs.jpg, waveform peaks and its length in frames."""
    out: dict[str, Any] = {}
    R = ffmpeg.fps_arg(fps)
    if _has_video(src):
        proxy = tmp / "proxy540.mp4"
        ops._run([ops.ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *ffmpeg.input_args(src),
                  "-vf", f"fps={R},scale=-2:{PROXY_HEIGHT}:flags=bicubic,format=yuv420p", "-r", R,
                  "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "12",
                  "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart", str(proxy)])
        info = ops.probe(proxy)
        out["proxy"] = proxy
        out["frames"] = info.frames
        secs = max(1, int(-(-info.frames * fps[1] // fps[0])))
        thumbs = tmp / "thumbs.jpg"
        cols = min(secs, 120)
        ops._run([ops.ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *ffmpeg.input_args(proxy),
                  "-vf", f"fps=1,scale=160:-2,tile={cols}x{-(-secs // cols)}", "-frames:v", "1", "-q:v", "5",
                  str(thumbs)])
        out["thumbs"] = thumbs
        th = 2 * round(160 * info.height / max(info.width, 1) / 2) if info.width else None
        out["thumbs_layout"] = {"every_s": 1, "count": secs, "columns": cols, "rows": -(-secs // cols),
                                "width": 160, "height": th}
    else:
        secs = timelines.probe_file_seconds(src)
        out["frames"] = timelines.to_frames(secs, fps) if secs is not None else None
    out["waveform"] = _waveform(src)
    return out


@handler(PROXY_KIND, pool="render", max_attempts=2)
def proxy_job(ctx: JobContext) -> dict:
    from studio.media.store import get_store
    asset_id = uuid.UUID(ctx.input["asset_id"])
    fps = tuple(ctx.input.get("fps") or (24, 1))
    with tenant_session(ctx.company_id) as db:
        a = db.get(Asset, asset_id)
        if a is None:
            raise LookupError("the source asset is gone")
        key, project_id = a.key, a.project_id
    store = get_store()
    with tempfile.TemporaryDirectory(prefix="proxy-") as tmpdir:
        tmp = pathlib.Path(tmpdir)
        src = _fetch(store, key, tmp / "src", "The source")
        ctx.progress("Making proxies")
        made = make_proxies(src, tmp, fps)
        stored: dict[str, uuid.UUID] = {}
        for kind, path, ctype in (("proxy540", made.get("proxy"), "video/mp4"),
                                  ("thumbs", made.get("thumbs"), "image/jpeg")):
            if path is None:
                continue
            res = Result(path, [], 0, None, None, True)
            stored[kind] = store_result(ctx.company_id, project_id, res, f"{kind}{path.suffix}", ctx.job.created_by)
    with tenant_session(ctx.company_id) as db:
        rows = {p.kind: p for p in db.scalars(select(MediaProxy).where(MediaProxy.asset_id == asset_id))}
        fps_d = Decimal(str(round(fps[0] / fps[1], 4)))
        specs = [("waveform", None, {"rate": WAVE_RATE, "peaks": made["waveform"]})]
        if "proxy540" in stored:
            specs.append(("proxy540", stored["proxy540"], {"height": PROXY_HEIGHT}))
        if "thumbs" in stored:
            specs.append(("thumbs", stored["thumbs"], made["thumbs_layout"]))
        for kind, ref, data in specs:
            p = rows.get(kind) or MediaProxy(company_id=ctx.company_id, asset_id=asset_id, kind=kind)
            p.asset_ref, p.fps, p.duration_frames, p.data = ref, fps_d, made.get("frames"), data
            db.add(p)
    return {"asset_id": str(asset_id), "frames": made.get("frames"), "kinds": sorted(["waveform", *stored])}


# --- triggers ------------------------------------------------------------------------------------------

def _on_verdict(payload: dict[str, Any]) -> None:
    if payload.get("subject_kind") != "take" or payload.get("verdict") != "approved":
        return
    from studio.takes.models import Take
    company = uuid.UUID(payload["company_id"])
    with tenant_session(company) as db:
        t = db.get(Take, uuid.UUID(payload["subject_id"]))
        project = db.get(Project, t.project_id) if t else None
        if t is None or t.media_id is None or project is None:
            return
        want_proxy(db, company, project.id, t.media_id, timelines.project_fps(project))


def register_triggers() -> None:
    try:
        from studio.review import events as review_events
        review_events.on("verdict_recorded", _on_verdict)
    except ImportError:
        pass
