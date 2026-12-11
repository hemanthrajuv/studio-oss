# SPDX-License-Identifier: AGPL-3.0-or-later
"""ffmpeg argument lists for timeline renders (design, "Render: ffmpeg filtergraph builder").

Everything is built as an argv list and run without a shell. Filter graphs contain only numbers, numeric
pad labels (`[v0]`, `[a3]`) and file paths Studio chose itself (temp files, LUTs copied to a temp name);
no text from the document (clip ids, line text, titles, names) ever reaches a graph or an argument.
Captions are sidecar files (`studio.delivery.captions`), never burnt in.

A render runs in three steps, each one ffmpeg call:
1. `mix_argv`: every audio clip trimmed (sample-exact), faded, gained and delayed to its absolute start,
   mixed per track (music ducked under voice by volume automation), the tracks mixed, padded or cut to the
   timeline's exact length, written as 48 kHz float WAV.
2. `loudnorm_measure_argv`: the first `loudnorm` pass over the mix (JSON on stderr).
3. `final_argv`: the video graph (per clip `fps` conform, frame-exact `trim`, scale/pad to the timeline
   frame, grade; black `color` gaps; `concat` on V1; reframe to the output size) plus the mix with the
   second, linear `loudnorm` pass, encoded with the preset's codecs to a temp file.
`ebur128_argv` measures the result.
"""
from __future__ import annotations

import dataclasses
import json
import math
import pathlib
import re
from fractions import Fraction
from typing import Any

from studio.edit.doc import Clip, Timeline
from studio.takes.ops import ffmpeg_bin

SR = 48000

# Every input Studio did not make itself is untrusted (uploads, provider output): ffmpeg may read it only as a
# plain local file in a media container. No network protocols, and no playlist or concat demuxers that could
# pull in other files or URLs (an "mp4" that is really an HLS or ffconcat list is refused).
INPUT_GUARD = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,wav,mp3,flac,ogg,aac"]


def input_args(path) -> list[str]:
    return [*INPUT_GUARD, "-i", str(path)]
TP_HEADROOM_DB = 0.5  # aim this far under the preset's true-peak ceiling: the encoder adds a little


@dataclasses.dataclass(frozen=True)
class Output:
    """What to write: size, rate, reframe and codecs, resolved from a preset and the timeline."""
    width: int
    height: int
    fps: tuple[int, int]
    aspect: str = "pad"  # crop | pad
    x_center: float = 0.5
    video: dict[str, Any] = dataclasses.field(default_factory=lambda: {"codec": "h264", "crf": 18})
    audio: dict[str, Any] = dataclasses.field(default_factory=lambda: {"codec": "aac", "bitrate_kbps": 192})
    container: str = "mp4"
    loudness: dict[str, float] | None = None
    x264_preset: str = "veryfast"


def fps_arg(fps: tuple[int, int]) -> str:
    return f"{fps[0]}/{fps[1]}"


def frames_to_samples(frames: int, fps: tuple[int, int]) -> int:
    return int(round(Fraction(frames) * SR * fps[1] / fps[0]))


def frames_to_seconds(frames: int, fps: tuple[int, int]) -> float:
    return frames * fps[1] / fps[0]


def _num(x: float) -> str:
    """A number for a filter option: plain decimal, never exponent notation."""
    if isinstance(x, int):
        return str(x)
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def even(n: float) -> int:
    v = int(round(n))
    return v if v % 2 == 0 else v + 1


# --- video -----------------------------------------------------------------------------------------

def grade_filters(c: Clip, lut_path: pathlib.Path | None) -> list[str]:
    g = c.grade
    if g is None or g.is_neutral():
        return []
    out: list[str] = []
    if lut_path is not None:
        out.append(f"lut3d=file={_path_opt(lut_path)}")
    if g.exposure:
        out.append(f"exposure=exposure={_num(g.exposure)}")
    if g.contrast != 1 or g.saturation != 1:
        out.append(f"eq=contrast={_num(g.contrast)}:saturation={_num(g.saturation)}")
    if g.temperature:
        out.append(f"colortemperature=temperature={_num(6500 - 3500 * g.temperature)}")
    return out


_SAFE_PATH = re.compile(r"^[A-Za-z0-9_./-]+$")


def _path_opt(p: pathlib.Path) -> str:
    """A file path as a filter option. Only paths Studio made (temp dirs, fixed names) are allowed; any
    character that means something to the filtergraph parser is refused rather than escaped."""
    s = str(p)
    if not _SAFE_PATH.match(s):
        raise ValueError(f"unsafe path for a filter option: {s!r}")
    return s


def reframe_filters(src_w: int, src_h: int, out: Output) -> list[str]:
    """From the timeline frame to the output frame: crop at x_center (or centred vertically) or pad."""
    if (src_w, src_h) == (out.width, out.height):
        return []
    a_src, a_out = src_w / src_h, out.width / out.height
    if out.aspect == "crop" and abs(a_src - a_out) > 1e-3:
        if a_out < a_src:  # narrower: crop the sides
            cw = min(src_w, even(src_h * a_out))
            x = min(max(0, int(round(out.x_center * src_w - cw / 2))), src_w - cw)
            crop = f"crop={cw}:{src_h}:{x}:0"
        else:  # wider: crop top and bottom, centred
            ch = min(src_h, even(src_w / a_out))
            crop = f"crop={src_w}:{ch}:0:{(src_h - ch) // 2}"
        return [crop, f"scale={out.width}:{out.height}:flags=lanczos", "setsar=1"]
    return [f"scale={out.width}:{out.height}:force_original_aspect_ratio=decrease:flags=lanczos",
            f"pad={out.width}:{out.height}:(ow-iw)/2:(oh-ih)/2:color=black", "setsar=1"]


@dataclasses.dataclass
class Graph:
    inputs: list[str]  # file paths, in -i order
    chains: list[str]
    out_label: str


def video_graph(tl: Timeline, paths: dict[str, pathlib.Path], out: Output, luts: dict[str, pathlib.Path],
                first_input: int = 0) -> Graph:
    """V1 as one stream `[vout]` of exactly `tl.length` frames (black where there is no clip)."""
    W, H, R = tl.width, tl.height, fps_arg(tl.fps)
    track = tl.track("video")
    clips = sorted(track.clips, key=lambda c: c.at) if track else []
    total = max(tl.length, 1)
    inputs: list[str] = []
    chains: list[str] = []
    segs: list[str] = []
    cursor = 0

    def gap(n: int) -> None:
        label = f"g{len(segs)}"
        chains.append(f"color=c=black:s={W}x{H}:r={R},trim=end_frame={n},setpts=PTS-STARTPTS,format=yuv420p[{label}]")
        segs.append(label)

    for c in clips:
        if c.at > cursor:
            gap(c.at - cursor)
        idx = first_input + len(inputs)
        inputs.append(str(paths[c.id]))
        label = f"v{len(segs)}"
        f = [f"fps={R}", f"trim=start_frame={c.src_in}:end_frame={c.src_out}", "setpts=PTS-STARTPTS",
             f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos",
             f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black", "setsar=1"]
        f += grade_filters(c, luts.get(c.id))
        f.append("format=yuv420p")
        chains.append(f"[{idx}:v]" + ",".join(f) + f"[{label}]")
        segs.append(label)
        cursor = c.end
    if total > cursor:
        gap(total - cursor)
    tail = ",".join([f"concat=n={len(segs)}:v=1:a=0", *reframe_filters(W, H, out), f"fps={fps_arg(out.fps)}",
                     "format=yuv420p"])
    chains.append("".join(f"[{s}]" for s in segs) + tail + "[vout]")
    return Graph(inputs, chains, "vout")


# --- audio -----------------------------------------------------------------------------------------

def ducking_expr(voice: list[tuple[float, float]], depth_db: float, attack_s: float, release_s: float) -> str:
    """Music volume as a function of t: 1 outside voice lines, 10^(-depth/20) during them, with linear
    ramps of `attack_s` before each line and `release_s` after it."""
    g = 10 ** (-depth_db / 20)
    terms = []
    for s, e in voice:
        a = max(attack_s, 1e-3)
        r = max(release_s, 1e-3)
        terms.append(f"if(lt(t,{_num(s)}),clip((t-{_num(s - a)})/{_num(a)},0,1),"
                     f"if(lte(t,{_num(e)}),1,clip(1-(t-{_num(e)})/{_num(r)},0,1)))")
    if not terms:
        return "1"
    u = terms[0]
    for t in terms[1:]:
        u = f"max({u},{t})"
    return f"1-{_num(1 - g)}*{u}"


def audio_graph(tl: Timeline, paths: dict[str, pathlib.Path], first_input: int = 0) -> Graph:
    """Every audio clip mixed into `[aout]`, exactly `tl.length` frames long (silence when there is none)."""
    fps = tl.fps
    total = frames_to_samples(max(tl.length, 1), fps)
    inputs: list[str] = []
    chains: list[str] = []
    track_labels: list[str] = []
    duck = tl.mix.ducking
    voice_ranges = [(frames_to_seconds(c.at, fps), frames_to_seconds(c.end, fps))
                    for t in tl.tracks if t.kind == "voice" for c in t.clips]
    for t in tl.tracks:
        if t.kind == "video" or not t.clips:
            continue
        labels = []
        for c in sorted(t.clips, key=lambda c: c.at):
            idx = first_input + len(inputs)
            inputs.append(str(paths[c.id]))
            label = f"a{idx}"
            n = frames_to_samples(c.length, fps)
            f = [f"aresample={SR}", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                 f"atrim=start_sample={frames_to_samples(c.src_in, fps)}:end_sample={frames_to_samples(c.src_out, fps)}",
                 "asetpts=PTS-STARTPTS", f"apad=whole_len={n}", f"atrim=end_sample={n}"]
            if c.gain_db:
                f.append(f"volume={_num(c.gain_db)}dB")
            if c.fade_in:
                f.append(f"afade=t=in:ss=0:d={_num(frames_to_seconds(c.fade_in, fps))}:curve=tri")
            if c.fade_out:
                st = frames_to_seconds(c.length - c.fade_out, fps)
                f.append(f"afade=t=out:st={_num(st)}:d={_num(frames_to_seconds(c.fade_out, fps))}:curve=tri")
            delay = frames_to_samples(c.at, fps)
            if delay:
                f.append(f"adelay=delays={delay}S:all=1")
            chains.append(f"[{idx}:a]" + ",".join(f) + f"[{label}]")
            labels.append(label)
        tl_label = f"t{len(track_labels)}"
        f = [f"amix=inputs={len(labels)}:normalize=0:dropout_transition=0"] if len(labels) > 1 else ["anull"]
        if t.gain_db:
            f.append(f"volume={_num(t.gain_db)}dB")
        if t.kind == "music" and duck.on and voice_ranges and duck.depth_db > 0:
            expr = ducking_expr(voice_ranges, duck.depth_db, duck.attack_ms / 1000, duck.release_ms / 1000)
            f.append(f"volume=volume='{expr}':eval=frame")
        chains.append("".join(f"[{x}]" for x in labels) + ",".join(f) + f"[{tl_label}]")
        track_labels.append(tl_label)
    if not track_labels:
        chains.append(f"anullsrc=r={SR}:cl=stereo,atrim=end_sample={total}[aout]")
        return Graph(inputs, chains, "aout")
    mix = (f"amix=inputs={len(track_labels)}:normalize=0:dropout_transition=0" if len(track_labels) > 1 else "anull")
    chains.append("".join(f"[{x}]" for x in track_labels) +
                  f"{mix},aformat=sample_fmts=flt:channel_layouts=stereo,apad=whole_len={total},atrim=end_sample={total}"
                  "[aout]")
    return Graph(inputs, chains, "aout")


def _base() -> list[str]:
    return [ffmpeg_bin(), "-nostdin", "-hide_banner", "-y"]


def mix_argv(tl: Timeline, paths: dict[str, pathlib.Path], dst: pathlib.Path) -> list[str]:
    g = audio_graph(tl, paths)
    args = _base() + ["-loglevel", "error"]
    for p in g.inputs:
        args += input_args(p)
    return args + ["-filter_complex", ";".join(g.chains), "-map", f"[{g.out_label}]", "-c:a", "pcm_f32le",
                   "-ar", str(SR), str(dst)]


def loudnorm_target(loud: dict[str, float]) -> tuple[float, float, float]:
    return float(loud["i"]), float(loud["tp"]) - TP_HEADROOM_DB, float(loud.get("lra", 11.0))


def loudnorm_measure_argv(src: pathlib.Path, loud: dict[str, float]) -> list[str]:
    i, tp, lra = loudnorm_target(loud)
    return _base() + ["-loglevel", "info", "-nostats", *input_args(src), "-af",
                      f"loudnorm=I={_num(i)}:TP={_num(tp)}:LRA={_num(lra)}:print_format=json", "-f", "null", "-"]


def parse_loudnorm(stderr: str) -> dict[str, Any]:
    m = re.search(r"\{\s*\"input_i\"[^{}]*\}", stderr)
    if not m:
        raise ValueError("loudnorm printed no measurement")
    return json.loads(m.group(0))


def is_silent(measured: dict[str, Any]) -> bool:
    try:
        v = float(measured.get("input_i"))
    except (TypeError, ValueError):
        return True
    return not math.isfinite(v) or v <= -70.0


def loudnorm_apply(loud: dict[str, float], measured: dict[str, Any]) -> str:
    i, tp, lra = loudnorm_target(loud)
    return (f"loudnorm=I={_num(i)}:TP={_num(tp)}:LRA={_num(lra)}:measured_I={_num(float(measured['input_i']))}"
            f":measured_TP={_num(float(measured['input_tp']))}:measured_LRA={_num(float(measured['input_lra']))}"
            f":measured_thresh={_num(float(measured['input_thresh']))}"
            f":offset={_num(float(measured['target_offset']))}:linear=true:print_format=summary")


def _video_codec(out: Output) -> list[str]:
    v = out.video or {}
    if v.get("codec") == "prores_hq":
        return ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-vendor", "apl0"]
    args = ["-c:v", "libx264", "-preset", v.get("x264_preset") or out.x264_preset, "-pix_fmt", "yuv420p"]
    if v.get("profile"):
        args += ["-profile:v", v["profile"]]
    if v.get("bitrate_kbps"):
        k = int(v["bitrate_kbps"])
        args += ["-b:v", f"{k}k", "-maxrate", f"{int(k * 1.5)}k", "-bufsize", f"{k * 2}k"]
    else:
        args += ["-crf", str(int(v.get("crf", 18)))]
    return args + ["-g", str(max(1, round(out.fps[0] / out.fps[1]) * 2))]


def _audio_codec(out: Output) -> list[str]:
    a = out.audio or {}
    rate = str(int(a.get("sample_rate") or SR))
    if a.get("codec") == "pcm":
        return ["-c:a", "pcm_s24le", "-ar", rate]
    return ["-c:a", "aac", "-b:a", f"{int(a.get('bitrate_kbps') or 192)}k", "-ar", rate]


def final_argv(tl: Timeline, paths: dict[str, pathlib.Path], mix: pathlib.Path, out: Output, dst: pathlib.Path, *,
               luts: dict[str, pathlib.Path] | None = None, measured: dict[str, Any] | None = None,
               progress: bool = True) -> list[str]:
    """The video graph plus the mix (normalised when `measured` is given), encoded to `dst`."""
    g = video_graph(tl, paths, out, luts or {})
    args = _base() + ["-loglevel", "error"]
    if progress:
        args += ["-progress", "pipe:1", "-nostats"]
    for p in g.inputs:
        args += input_args(p)
    mix_idx = len(g.inputs)
    args += input_args(mix)
    afilters = [f"aresample={SR}"]
    if measured is not None and out.loudness:
        afilters = [loudnorm_apply(out.loudness, measured), f"aresample={int((out.audio or {}).get('sample_rate') or SR)}"]
    total = frames_to_samples(max(tl.length, 1), tl.fps)
    afilters += ["aformat=channel_layouts=stereo", f"apad=whole_len={total}", f"atrim=end_sample={total}"]
    chains = g.chains + [f"[{mix_idx}:a]" + ",".join(afilters) + "[afinal]"]
    args += ["-filter_complex", ";".join(chains), "-map", f"[{g.out_label}]", "-map", "[afinal]",
             "-r", fps_arg(out.fps), "-frames:v", str(_out_frames(tl, out))]
    args += _video_codec(out) + _audio_codec(out)
    if out.container == "mp4":
        args += ["-movflags", "+faststart"]
    return args + [str(dst)]


def _out_frames(tl: Timeline, out: Output) -> int:
    """Frames of the output at its own rate (the timeline's length in time)."""
    secs = Fraction(max(tl.length, 1) * tl.fps[1], tl.fps[0])
    return int(round(secs * out.fps[0] / out.fps[1]))


def ebur128_argv(src: pathlib.Path) -> list[str]:
    return _base() + ["-loglevel", "info", "-nostats", *input_args(src), "-map", "0:a:0", "-af",
                      "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]


def parse_ebur128(stderr: str) -> tuple[float | None, float | None]:
    """(integrated LUFS, true peak dBTP) from the ebur128 summary; None for -inf / silence."""
    summary = stderr[stderr.rfind("Summary:"):] if "Summary:" in stderr else stderr
    i = re.search(r"I:\s+(-?[\d.]+|-inf)\s+LUFS", summary)
    tp = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf)\s+dBFS", summary)

    def num(m):
        if not m or m.group(1) == "-inf":
            return None
        v = float(m.group(1))
        return v if v > -70 else None
    return num(i), num(tp)
