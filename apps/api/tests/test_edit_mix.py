# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 4.1-4.3: gain and fades, ducking under voice, two-pass loudness to the preset target and
silent timelines. Levels are measured on rendered files with ffmpeg `astats` per segment."""
import pathlib
import re
import subprocess
import uuid

import pytest

from editfixtures import make_av, make_tone, needs_ffmpeg
from studio.edit import doc, ffmpeg
from studio.edit.render import render_files
from studio.takes.ops import ffmpeg_bin

pytestmark = needs_ffmpeg


def rms_db(path: pathlib.Path, start: float, end: float) -> float:
    """RMS level (dBFS) of [start, end) seconds of the file's first audio stream."""
    p = subprocess.run([ffmpeg_bin(), "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                        "-af", f"atrim=start={start}:end={end},astats=metadata=0:measure_perchannel=none",
                        "-f", "null", "-"], capture_output=True, text=True, check=True)
    m = re.findall(r"RMS level dB:\s*(-?[\d.]+|-inf)", p.stderr)
    assert m, p.stderr[-500:]
    return float("-inf") if m[-1] == "-inf" else float(m[-1])


def timeline(*tracks: dict, length_hint: int = 0) -> doc.Timeline:
    by_kind = {t["kind"]: t for t in tracks}
    full = [by_kind.get(k, {"id": i, "kind": k, "clips": []})
            for i, k in (("V1", "video"), ("A1", "voice"), ("A2", "music"), ("A3", "effects"))]
    return doc.parse({"schema": "studio.timeline/1", "fps": [24, 1], "width": 320, "height": 180, "tracks": full})


def clip(cid: str, at: int, length: int, **kw) -> dict:
    return {"id": cid, "source": {"type": "asset", "asset_id": str(uuid.uuid4())}, "src_in": 0,
            "src_out": length, "at": at, **kw}


def mix(tmp: pathlib.Path, tl: doc.Timeline, paths: dict[str, pathlib.Path]) -> pathlib.Path:
    out = tmp / "mix.wav"
    subprocess.run(ffmpeg.mix_argv(tl, paths, out), check=True)
    return out


def reference(tmp: pathlib.Path, music: pathlib.Path, frames: int) -> float:
    """The level of the music in a mix with no gain or fades (the fixture's own level after up-mixing)."""
    tl = timeline({"id": "A2", "kind": "music", "clips": [clip("m1", 0, frames)]})
    out = tmp / "ref.wav"
    subprocess.run(ffmpeg.mix_argv(tl, {"m1": music}, out), check=True)
    return rms_db(out, 1.0, 2.0)


def test_fade_out_falls_to_silence_over_two_seconds(tmp_path):
    music = make_tone(tmp_path / "m.wav", 6, 220, -12)
    ref = reference(tmp_path, music, 144)
    tl = timeline({"id": "A2", "kind": "music", "clips": [clip("m1", 0, 144, fade_out=48, gain_db=-3)]})
    out = mix(tmp_path, tl, {"m1": music})
    full = rms_db(out, 2.0, 3.5)
    assert abs(full - (ref - 3)) < 0.5  # clip gain -3 dB
    steps = [rms_db(out, 4.0 + i * 0.4, 4.4 + i * 0.4) for i in range(5)]
    assert all(b < a for a, b in zip([full, *steps], steps)), steps  # falling throughout the last 2 s
    assert rms_db(out, 5.95, 6.0) < full - 30  # silence at the end of the clip


def test_fade_in_and_track_gain(tmp_path):
    music = make_tone(tmp_path / "m.wav", 4, 220, -12)
    ref = reference(tmp_path, music, 96)
    tl = timeline({"id": "A2", "kind": "music", "gain_db": -6, "clips": [clip("m1", 0, 96, fade_in=24)]})
    out = mix(tmp_path, tl, {"m1": music})
    assert rms_db(out, 0.0, 0.1) < rms_db(out, 0.5, 0.6) < rms_db(out, 2.0, 3.0)
    assert abs(rms_db(out, 2.0, 3.0) - (ref - 6)) < 0.5  # track gain -6 dB


def test_music_ducks_about_9_db_under_a_voice_line(tmp_path):
    music = make_tone(tmp_path / "m.wav", 10, 220, -12)
    voice = make_tone(tmp_path / "v.wav", 3, 3000, -100)  # inaudible: what is measured is the music
    tl = timeline({"id": "A1", "kind": "voice", "clips": [clip("v1", 96, 72)]},  # 4 s to 7 s
                  {"id": "A2", "kind": "music", "clips": [clip("m1", 0, 240)]})
    out = mix(tmp_path, tl, {"m1": music, "v1": voice})
    before, during, after = rms_db(out, 2.5, 3.5), rms_db(out, 4.3, 6.7), rms_db(out, 7.7, 8.7)
    assert abs((before - during) - 9) <= 1.5, (before, during)
    assert abs((after - during) - 9) <= 1.5, (after, during)
    # ducking off: no dip
    tl.mix.ducking.on = False
    flat = mix(tmp_path, tl, {"m1": music, "v1": voice})
    assert abs(rms_db(flat, 2.5, 3.5) - rms_db(flat, 4.3, 6.7)) < 0.5


SPEC = {"width": 320, "height": 180, "fps": [24, 1], "aspect": "pad", "video": {"codec": "h264", "crf": 30},
        "audio": {"codec": "aac", "bitrate_kbps": 128}, "loudness": {"i": -14.0, "tp": -1.0, "lra": 11.0}}


@pytest.mark.parametrize("level", [-30, -3])
def test_loudness_normalised_to_minus_14_lufs_and_minus_1_dbtp(tmp_path, level):
    video = make_av(tmp_path / "v.mp4", 4, 24, tone_hz=None)
    music = make_tone(tmp_path / "m.wav", 4, 440, level)
    tl = timeline({"id": "V1", "kind": "video", "clips": [clip("c1", 0, 96)]},
                  {"id": "A2", "kind": "music", "clips": [clip("m1", 0, 96)]})
    res = render_files(None, tl, {"c1": video, "m1": music}, SPEC, tmp_path)
    assert not res.silent
    assert abs(res.lufs_i - (-14.0)) <= 1.0, res.lufs_i
    assert res.true_peak <= -1.0, res.true_peak


def test_silent_timeline_renders_and_records_silent(tmp_path):
    video = make_av(tmp_path / "v.mp4", 2, 24, tone_hz=None)
    tl = timeline({"id": "V1", "kind": "video", "clips": [clip("c1", 0, 48)]})
    res = render_files(None, tl, {"c1": video}, SPEC, tmp_path)
    assert res.silent and res.lufs_i is None and res.true_peak is None
    assert res.frames == 48
