# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 2.1: the `studio.timeline/1` document and every refusal in the timeline spec."""
import uuid

import pytest

from studio.edit import doc

T1, T2, A1 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def tl(**over) -> dict:
    d = {"schema": "studio.timeline/1", "fps": [24, 1], "width": 1920, "height": 1080,
         "mix": {"ducking": {"on": True, "depth_db": 9, "attack_ms": 150, "release_ms": 400}},
         "tracks": [
             {"id": "V1", "kind": "video", "clips": [
                 {"id": "c1", "source": {"type": "take", "take_id": str(T1), "version": 3},
                  "src_in": 0, "src_out": 77, "at": 0},
                 {"id": "c2", "source": {"type": "take", "take_id": str(T2)}, "src_in": 10, "src_out": 58,
                  "at": 77}]},
             {"id": "A1", "kind": "voice", "clips": [
                 {"id": "v1", "source": {"type": "asset", "asset_id": str(A1)}, "src_in": 0, "src_out": 48,
                  "at": 12, "text": "We count them in, we count them out."}]},
             {"id": "A2", "kind": "music", "clips": []}, {"id": "A3", "kind": "effects", "clips": []}],
         "markers": []}
    d.update(over)
    return d


def lengths() -> dict:
    return {f"take:{T1}": 96, f"take:{T2}": 72, f"asset:{A1}": 72}


def test_valid_document_round_trips():
    t = doc.check(doc.parse(tl()), lengths())
    assert t.length == 77 + 48
    assert t.dump()["schema"] == "studio.timeline/1"
    assert doc.parse(t.dump()).dump() == t.dump()


def refused(d: dict, code: str, clip: str | None = None):
    with pytest.raises(doc.Invalid) as e:
        doc.check(doc.parse(d), lengths())
    assert e.value.code == code, e.value.message
    if clip:
        assert e.value.clip == clip and clip in e.value.message
    return e.value


def test_out_before_in_is_refused_naming_the_clip():
    d = tl()
    d["tracks"][0]["clips"][1]["src_out"] = 10
    refused(d, "empty_range", "c2")


def test_overlap_on_one_track_is_refused_naming_the_clip():
    d = tl()
    d["tracks"][0]["clips"][1]["at"] = 70
    e = refused(d, "overlap", "c2")
    assert "c1" in e.message


def test_range_outside_the_source_is_refused_naming_the_clip():
    d = tl()
    d["tracks"][0]["clips"][1]["src_out"] = 80  # T2 has 72 frames
    e = refused(d, "outside_source", "c2")
    assert "72" in e.message


def test_same_frames_on_different_tracks_are_fine():
    d = tl()
    d["tracks"][1]["clips"][0]["at"] = 0
    doc.check(doc.parse(d), lengths())


def test_duplicate_clip_ids_and_wrong_tracks_are_refused():
    d = tl()
    d["tracks"][1]["clips"][0]["id"] = "c1"
    refused(d, "duplicate_clip", "c1")
    d = tl()
    d["tracks"][1]["clips"][0]["source"] = {"type": "take", "take_id": str(T1)}
    refused(d, "wrong_track", "v1")


def test_fades_longer_than_the_clip_are_refused():
    d = tl()
    d["tracks"][1]["clips"][0].update(fade_in=30, fade_out=30)
    refused(d, "fades_too_long", "v1")


def test_bad_shapes_are_refused_in_words():
    for bad in (tl(schema="studio.timeline/2"), tl(fps=[0, 1]), tl(extra=1)):
        with pytest.raises(doc.Invalid) as e:
            doc.parse(bad)
        assert e.value.code == "bad_document"
    d = tl()
    d["tracks"][0]["clips"][0]["at"] = -1
    with pytest.raises(doc.Invalid):
        doc.parse(d)


def test_timecode():
    assert doc.timecode(24 * 3661 + 5, (24, 1)) == "01:01:01:05"
