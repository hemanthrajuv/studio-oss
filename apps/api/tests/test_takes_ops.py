# SPDX-License-Identifier: AGPL-3.0-or-later
"""Free salvage ops on fixture clips (takes-and-edits 4.2): retrim, punch-in, flip, frame grab. No database."""
import pytest

from studio.takes import ops
from tests.takesfixtures import make_clip, needs_ffmpeg, sha, side_means

pytestmark = needs_ffmpeg


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    return make_clip(tmp_path_factory.mktemp("clips") / "take.mp4", seconds=4.0, fps=25)


def test_probe(clip):
    info = ops.probe(clip)
    assert (info.width, info.height, info.fps, info.frames) == (320, 180, 25.0, 100)
    assert info.duration_s == pytest.approx(4.0)


def test_retrim_makes_a_new_clip_of_the_range_and_leaves_the_original(clip, tmp_path):
    before = sha(clip)
    r = ops.retrim(clip, tmp_path / "trim.mp4", 0.8, 3.2)
    assert r.op == "retrim"
    assert r.info.duration_s == pytest.approx(2.4, abs=1 / 25)
    assert r.info.frames == 60
    assert r.ops["in_s"] == 0.8 and r.ops["out_s"] == 3.2
    assert (r.ops["in_frame"], r.ops["out_frame"]) == (20, 80)
    assert sha(clip) == before
    assert ops.probe(clip).frames == 100


def test_retrim_snaps_to_frames_and_records_the_snapped_range(clip, tmp_path):
    r = ops.retrim(clip, tmp_path / "snap.mp4", 0.81, 1.99)   # 20.25 -> 20, 49.75 -> 50
    assert (r.ops["in_frame"], r.ops["out_frame"]) == (20, 50)
    assert r.info.frames == 30
    assert r.ops["requested"] == {"in_s": 0.81, "out_s": 1.99}


@pytest.mark.parametrize("a,b,msg", [(-0.1, 2, "within the take"), (1, 9, "within the take"),
                                     (2.0, 2.0, "at least one frame"), (0, 4.0, "nothing to trim")])
def test_retrim_refuses_bad_ranges(clip, tmp_path, a, b, msg):
    with pytest.raises(ops.OpError, match=msg):
        ops.retrim(clip, tmp_path / "bad.mp4", a, b)
    assert not (tmp_path / "bad.mp4").exists()


def test_punch_in_records_the_crop_and_keeps_source_size(clip, tmp_path):
    before = sha(clip)
    r = ops.punch_in(clip, tmp_path / "punch.mp4", 1.3, 0.5, 0.4)
    assert r.op == "punch_in"
    assert r.ops["crop"] == {"x": 37, "y": 3, "w": 246, "h": 138}
    assert r.ops["scale"] == 1.3 and r.ops["center"] == [0.5, 0.4]
    assert (r.info.width, r.info.height) == (320, 180)
    assert r.info.frames == 100
    assert sha(clip) == before


def test_punch_in_warns_below_delivery_height(clip, tmp_path):
    r = ops.punch_in(clip, tmp_path / "p1.mp4", 1.3)
    assert r.warnings and "below delivery resolution" in r.warnings[0] and "1080p" in r.warnings[0]
    ok = ops.punch_in(clip, tmp_path / "p2.mp4", 1.3, delivery_height=120)
    assert ok.warnings == []


def test_punch_crop_stays_inside_the_frame():
    assert ops.punch_crop(1920, 1080, 2.0, 1.0, 1.0) == {"x": 960, "y": 540, "w": 960, "h": 540}
    assert ops.punch_crop(1920, 1080, 2.0, 0.0, 0.0) == {"x": 0, "y": 0, "w": 960, "h": 540}
    with pytest.raises(ops.OpError, match="scale"):
        ops.punch_crop(1920, 1080, 1.0)
    with pytest.raises(ops.OpError, match="scale"):
        ops.punch_crop(1920, 1080, 9.0)
    with pytest.raises(ops.OpError, match="centre"):
        ops.punch_crop(1920, 1080, 1.5, 1.2, 0.5)


def test_flip_mirrors_the_frame(clip, tmp_path):
    before = sha(clip)
    left, right = side_means(clip)
    assert left > 200 and right < 30
    r = ops.flip(clip, tmp_path / "flip.mp4")
    assert r.ops == {"op": "flip", "axis": "horizontal"}
    fl, fr = side_means(tmp_path / "flip.mp4")
    assert fr > 200 and fl < 30
    assert r.info.frames == 100
    assert sha(clip) == before


def test_ops_never_write_over_the_source(clip):
    with pytest.raises(ops.OpError, match="never overwritten"):
        ops.flip(clip, clip)


def test_frame_grab_last_and_at_a_time(clip, tmp_path):
    last = ops.grab_frame(clip, tmp_path / "last.png")
    assert last["frame"] == 99 and last["t"] == pytest.approx(3.96)
    at = ops.grab_frame(clip, tmp_path / "t.png", 1.9)
    assert at["frame"] == 48 and (tmp_path / "t.png").stat().st_size > 0
    with pytest.raises(ops.OpError):
        ops.grab_frame(clip, tmp_path / "x.png", 5.0)


def test_missing_ffmpeg_is_a_clear_error(clip, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_FFPROBE", "/nonexistent/ffprobe")
    with pytest.raises(ops.FfmpegError, match="not installed"):
        ops.flip(clip, tmp_path / "f.mp4")
