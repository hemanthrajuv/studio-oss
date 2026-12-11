# SPDX-License-Identifier: AGPL-3.0-or-later
"""Free salvage operations on a take's video file: retrim, punch-in and flip (salvage spec, "Free rungs
run without a quote"), plus a frame grab for re-seed.

Pure functions over files: they read a source clip, write a new clip and return what was done, so the
`render.salvage` job can store a new take whose `ops` records it. The source is never written to.
Every op re-encodes (libx264, yuv420p, the source frame rate) so cuts land on exact frames, and drops the
audio track: takes are stored without relying on a model's native audio (design, Risks).
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
import pathlib
import subprocess
from fractions import Fraction
from typing import Any

FFMPEG_TIMEOUT_S = 300
DEFAULT_DELIVERY_HEIGHT = 1080
MAX_PUNCH_SCALE = 4.0


class OpError(ValueError):
    """A salvage op the input does not allow (bad range, bad scale). Shown to the person as is."""


class FfmpegError(RuntimeError):
    """ffmpeg or ffprobe failed; carries the tail of its stderr."""


def ffmpeg_bin() -> str:
    return os.environ.get("STUDIO_FFMPEG", "ffmpeg")


def ffprobe_bin() -> str:
    return os.environ.get("STUDIO_FFPROBE", "ffprobe")


def _run(args: list[str], timeout: float = FFMPEG_TIMEOUT_S) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError as e:
        raise FfmpegError(f"{args[0]} is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise FfmpegError(f"{pathlib.Path(args[0]).name} timed out after {timeout:.0f} s") from e
    if p.returncode != 0:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()[-5:]
        raise FfmpegError(f"{pathlib.Path(args[0]).name} failed: " + " | ".join(tail))
    return p


@dataclasses.dataclass(frozen=True)
class ClipInfo:
    duration_s: float
    fps: float
    width: int
    height: int
    frames: int

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def probe(path: str | pathlib.Path) -> ClipInfo:
    """Duration, frame rate, size and frame count of a clip's first video stream."""
    p = _run([ffprobe_bin(), "-v", "error", "-select_streams", "v:0", "-count_frames",
              "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_read_frames:format=duration",
              "-of", "json", str(path)], timeout=60)
    data = json.loads(p.stdout or b"{}")
    streams = data.get("streams") or []
    if not streams:
        raise FfmpegError(f"no video stream in {pathlib.Path(path).name}")
    s = streams[0]
    rate = s.get("avg_frame_rate") or "0/0"
    if rate in ("0/0", "0/1"):
        rate = s.get("r_frame_rate") or "0/1"
    num, _, den = rate.partition("/")
    fps = float(Fraction(int(num), int(den or 1))) if int(den or 1) else 0.0
    frames = int(s.get("nb_read_frames") or 0)
    duration = frames / fps if frames and fps else float((data.get("format") or {}).get("duration") or 0)
    return ClipInfo(duration_s=round(duration, 4), fps=round(fps, 4), width=int(s["width"]),
                    height=int(s["height"]), frames=frames)


@dataclasses.dataclass(frozen=True)
class OpResult:
    """What an op did: `ops` goes into the derived take's `ops` column (lineage), `info` describes the
    output clip, `warnings` are shown to the person (for example a punch-in below delivery size)."""
    op: str
    ops: dict[str, Any]
    info: ClipInfo
    warnings: list[str] = dataclasses.field(default_factory=list)


def _encode(src: pathlib.Path, dst: pathlib.Path, vf: str, fps: float) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
          "-vf", vf, "-an", "-r", _fps_arg(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
          "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)])


def _fps_arg(fps: float) -> str:
    f = Fraction(fps).limit_denominator(1001)
    return f"{f.numerator}/{f.denominator}"


def _same_file(a: pathlib.Path, b: pathlib.Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _paths(src: str | pathlib.Path, dst: str | pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    s, d = pathlib.Path(src), pathlib.Path(dst)
    if _same_file(s, d):
        raise OpError("a salvage op writes a new clip; the original is never overwritten")
    return s, d


def retrim(src: str | pathlib.Path, dst: str | pathlib.Path, in_s: float, out_s: float) -> OpResult:
    """Keep `in_s`..`out_s` of the clip. Both ends snap to the nearest frame of the source rate; the
    recorded range is the snapped one, so the new take's length is exactly what the ops say."""
    s, d = _paths(src, dst)
    info = probe(s)
    if not (math.isfinite(in_s) and math.isfinite(out_s)):
        raise OpError("the range needs two numbers")
    if in_s < 0 or out_s > info.duration_s + 1e-6:
        raise OpError(f"the range must lie within the take (0–{info.duration_s:g} s)")
    start_f, end_f = round(in_s * info.fps), round(out_s * info.fps)
    end_f = min(end_f, info.frames or end_f)
    if end_f - start_f < 1:
        raise OpError("the range must keep at least one frame")
    if (start_f, end_f) == (0, info.frames):
        raise OpError("the range keeps the whole take; nothing to trim")
    vf = f"trim=start_frame={start_f}:end_frame={end_f},setpts=PTS-STARTPTS"
    _encode(s, d, vf, info.fps)
    out = probe(d)
    ops = {"op": "retrim", "in_s": round(start_f / info.fps, 4), "out_s": round(end_f / info.fps, 4),
           "in_frame": start_f, "out_frame": end_f, "requested": {"in_s": in_s, "out_s": out_s}}
    return OpResult("retrim", ops, out)


def punch_crop(width: int, height: int, scale: float, cx: float = 0.5, cy: float = 0.5) -> dict[str, int]:
    """The source-pixel crop for a punch-in of `scale` centred on (`cx`, `cy`) given as fractions of the
    frame. Even sizes (yuv420p), aspect kept, the box moved inside the frame rather than padded."""
    if not (1.0 < scale <= MAX_PUNCH_SCALE):
        raise OpError(f"punch-in scale must be above 1 and at most {MAX_PUNCH_SCALE:g}")
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0):
        raise OpError("the punch-in centre must lie inside the frame")
    w = max(2, int(width / scale) // 2 * 2)
    h = max(2, int(height / scale) // 2 * 2)
    x = min(max(round(cx * width - w / 2), 0), width - w)
    y = min(max(round(cy * height - h / 2), 0), height - h)
    return {"x": int(x), "y": int(y), "w": w, "h": h}


def punch_in(src: str | pathlib.Path, dst: str | pathlib.Path, scale: float, cx: float = 0.5,
             cy: float = 0.5, delivery_height: int = DEFAULT_DELIVERY_HEIGHT) -> OpResult:
    """Crop `1/scale` of the frame around the centre and scale it back to the source size. Warns when
    the crop holds fewer source rows than the project's delivery height: the result is upscaled."""
    s, d = _paths(src, dst)
    info = probe(s)
    crop = punch_crop(info.width, info.height, scale, cx, cy)
    vf = (f"crop={crop['w']}:{crop['h']}:{crop['x']}:{crop['y']},"
          f"scale={info.width}:{info.height}:flags=lanczos,setsar=1")
    _encode(s, d, vf, info.fps)
    warnings = []
    if crop["h"] < delivery_height:
        warnings.append(f"below delivery resolution: the punch-in keeps {crop['h']} source rows, "
                        f"under the {delivery_height}p delivery height, so it is upscaled")
    ops = {"op": "punch_in", "scale": scale, "center": [cx, cy], "crop": crop,
           "source_size": [info.width, info.height], "delivery_height": delivery_height}
    return OpResult("punch_in", ops, probe(d), warnings)


def flip(src: str | pathlib.Path, dst: str | pathlib.Path) -> OpResult:
    """Mirror the take left to right. Continuity checks (`studio.takes.continuity`) run before this."""
    s, d = _paths(src, dst)
    info = probe(s)
    _encode(s, d, "hflip", info.fps)
    return OpResult("flip", {"op": "flip", "axis": "horizontal"}, probe(d))


def grab_frame(src: str | pathlib.Path, dst: str | pathlib.Path, t: float | None = None) -> dict[str, Any]:
    """One frame as PNG: at `t` seconds, or the last frame when `t` is None (re-seed, last frame)."""
    s, d = _paths(src, dst)
    info = probe(s)
    if t is not None and not (0 <= t <= info.duration_s):
        raise OpError(f"the frame time must lie within the take (0–{info.duration_s:g} s)")
    index = (info.frames - 1) if t is None else min(round(t * info.fps), max(info.frames - 1, 0))
    d.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(s),
          "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", "-update", "1", str(d)])
    return {"op": "frame", "t": round(index / info.fps, 4) if info.fps else 0.0, "frame": index,
            "width": info.width, "height": info.height}
