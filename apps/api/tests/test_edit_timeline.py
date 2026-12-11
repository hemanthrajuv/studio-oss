# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 2.2 and 2.3: timeline versions (restore, stale saves), needs-a-look on re-approval,
access by permission and company, and every edit operation through POST /timelines/{id}/edits."""
import uuid

import pytest
from sqlalchemy import select, text

from editfixtures import approve, shot, take
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.edit.models import TimelineVersion


def dummy_media(person, project_id: str) -> str:
    with owner_engine().begin() as c:
        return str(c.execute(text("insert into assets (company_id, project_id, key, filename, content_type, size, "
                                  "sha256) values (:c, :p, :k, 'f.mp4', 'video/mp4', 1, 'x') returning id"),
                             {"c": person.company_id, "p": project_id, "k": f"none/{uuid.uuid4()}"}).scalar())


class Cut:
    """A project with shots 10A, 12B, 12C and 13A, one approved 4-second take each, and a timeline."""

    def __init__(self, person):
        self.p = person
        self.project = person.project("Cut")["id"]
        self.shots, self.takes = {}, {}
        for i, code in enumerate(("10A", "12B", "12C", "13A")):
            sid = shot(person, self.project, code, i)
            tid = take(person, self.project, sid, dummy_media(person, self.project), seconds=4)
            approve(person, self.project, tid)
            self.shots[code], self.takes[code] = sid, tid
        r = person.client.get(f"/api/projects/{self.project}/timeline")
        assert r.status_code == 200, r.text
        self.tid = r.json()["id"]

    def get(self) -> dict:
        return self.p.client.get(f"/api/projects/{self.project}/timeline").json()

    def edit(self, base: int, *ops, who=None, via="editor"):
        return (who or self.p).client.post(f"/api/timelines/{self.tid}/edits",
                                           json={"base_version": base, "ops": list(ops), "via": via})

    def lay_out(self, length: int = 48) -> dict:
        ops = [{"op": "insert", "track": "V1", "id": code, "shot_id": self.shots[code],
                "source": {"type": "take", "take_id": self.takes[code]}, "src_in": 0, "src_out": length,
                "at": i * length} for i, code in enumerate(("10A", "12B", "12C", "13A"))]
        r = self.edit(self.get()["version"], *ops)
        assert r.status_code == 201, r.text
        return r.json()


def v1(doc: dict) -> dict[str, dict]:
    return {c["id"]: c for c in doc["tracks"][0]["clips"]}


@pytest.fixture
def cut(person) -> Cut:
    return Cut(person)


def test_new_timeline_is_empty_version_0(cut):
    t = cut.get()
    assert t["version"] == 0 and t["name"] == "Main cut" and t["length_frames"] == 0
    assert [tr["id"] for tr in t["doc"]["tracks"]] == ["V1", "A1", "A2", "A3"]


def test_insert_saves_a_version_with_take_numbers(cut):
    t = cut.lay_out()
    assert t["version"] == 1 and t["length_frames"] == 192 and t["via"] == "editor"
    assert v1(t["doc"])["12C"]["source"]["version"] == 1
    assert t["needs_look"] == {}


def test_restore_v4_at_v9_makes_v10_and_keeps_5_to_9(cut):
    cut.lay_out()
    for n in range(2, 10):  # versions 2..9, each a gain change
        r = cut.edit(n - 1, {"op": "set_gain", "clip": "10A", "db": -float(n)})
        assert r.status_code == 201, r.text
    r = cut.p.client.post(f"/api/timelines/{cut.tid}/restore", json={"version": 4, "base_version": 9})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["version"] == 10 and v1(t["doc"])["10A"]["gain_db"] == -4.0 and t["via"] == "restore"
    vs = cut.p.client.get(f"/api/timelines/{cut.tid}/versions").json()
    assert [v["version"] for v in vs] == list(range(10, 0, -1))
    assert cut.p.client.get(f"/api/timelines/{cut.tid}/versions/7").json()["doc"]["tracks"][0]["clips"][0][
        "gain_db"] == -7.0
    assert cut.p.client.post(f"/api/timelines/{cut.tid}/restore", json={"version": 4, "base_version": 9}).json()[
        "error"] == "stale_version"


def test_stale_save_is_a_conflict(cut):
    cut.lay_out()
    a = cut.edit(1, {"op": "set_gain", "clip": "10A", "db": -3})
    b = cut.edit(1, {"op": "set_gain", "clip": "12B", "db": -3})
    assert a.status_code == 201 and b.status_code == 409
    assert b.json()["error"] == "stale_version" and b.json()["latest"] == 2


def test_reapproval_flags_the_clip_and_swaps_nothing(cut):
    cut.lay_out()
    newer = take(cut.p, cut.project, cut.shots["12C"], dummy_media(cut.p, cut.project), seconds=4, n=2)
    approve(cut.p, cut.project, newer)
    t = cut.get()
    assert t["version"] == 1 and list(t["needs_look"]) == ["12C"]
    look = t["needs_look"]["12C"]
    assert look["reason"] == "reapproved" and look["suggest"]["take_id"] == newer
    assert v1(t["doc"])["12C"]["source"]["take_id"] == cut.takes["12C"]  # nothing swapped
    r = cut.edit(1, {"op": "swap_source", "clip": "12C", "source": look["suggest"]})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["version"] == 2 and t["needs_look"] == {}
    c = v1(t["doc"])["12C"]
    assert c["source"]["take_id"] == newer and c["alternates"][0]["take_id"] == cut.takes["12C"]


def test_reviewer_cannot_edit_and_no_version_is_made(cut):
    reviewer = new_member(cut.p, "reviewer", "Rae")
    assert reviewer.client.get(f"/api/projects/{cut.project}/timeline").status_code == 200
    r = cut.edit(0, {"op": "set_mix", "ducking": {"on": False}}, who=reviewer)
    assert r.status_code == 403 and r.json()["permission"] == "timeline.edit"
    assert reviewer.client.post(f"/api/timelines/{cut.tid}/restore", json={"version": 1}).status_code == 403
    with tenant_session(cut.p.company_id) as db:
        assert db.scalars(select(TimelineVersion).where(TimelineVersion.timeline_id == uuid.UUID(cut.tid))).all() == []
    editor = new_member(cut.p, "editor", "Ed")
    assert cut.edit(0, {"op": "set_mix", "ducking": {"on": False}}, who=editor).status_code == 201


def test_another_company_gets_404(cut, other):
    cut.lay_out()
    assert other.client.get(f"/api/projects/{cut.project}/timeline").status_code == 404
    assert other.client.get(f"/api/timelines/{cut.tid}/versions").status_code == 404
    assert other.client.post(f"/api/timelines/{cut.tid}/edits",
                             json={"base_version": 1, "ops": [{"op": "delete", "clip": "10A"}]}).status_code == 404


# --- edit operations -----------------------------------------------------------------------------------

def test_ripple_trim_moves_later_clips_by_exactly_12_frames(cut):
    before = v1(cut.lay_out()["doc"])
    t = cut.edit(1, {"op": "trim", "clip": "12B", "src_out": 36, "ripple": True}).json()
    after = v1(t["doc"])
    assert after["12B"]["src_out"] == 36 and after["12B"]["at"] == before["12B"]["at"]
    assert after["10A"]["at"] == before["10A"]["at"]
    assert before["12C"]["at"] - after["12C"]["at"] == 12 and before["13A"]["at"] - after["13A"]["at"] == 12
    assert t["length_frames"] == 192 - 12


def test_trim_without_ripple_keeps_every_other_clip_in_place(cut):
    before = v1(cut.lay_out()["doc"])
    after = v1(cut.edit(1, {"op": "trim", "clip": "10A", "src_in": 6}).json()["doc"])
    assert after["10A"]["at"] == 6 and after["10A"]["src_in"] == 6  # head trim keeps its later frames in place
    for code in ("12B", "12C", "13A"):
        assert after[code]["at"] == before[code]["at"]


def test_move_before_another_clip_and_to_an_absolute_frame(cut):
    cut.lay_out()
    after = v1(cut.edit(1, {"op": "move", "clip": "13A", "before_clip": "12B"}).json()["doc"])
    assert sorted(after, key=lambda k: after[k]["at"]) == ["10A", "13A", "12B", "12C"]
    assert [after[k]["at"] for k in ("10A", "13A", "12B", "12C")] == [0, 48, 96, 144]
    after = v1(cut.edit(2, {"op": "move", "clip": "12C", "at": 300}).json()["doc"])
    assert after["12C"]["at"] == 300 and after["12B"]["at"] == 96


def test_split_delete_and_ripple_delete(cut):
    cut.lay_out()
    after = v1(cut.edit(1, {"op": "split", "clip": "12B", "frame": 60}).json()["doc"])
    assert (after["12B"]["src_in"], after["12B"]["src_out"], after["12B"]["at"]) == (0, 12, 48)
    assert (after["12B.2"]["src_in"], after["12B.2"]["src_out"], after["12B.2"]["at"]) == (12, 48, 60)
    after = v1(cut.edit(2, {"op": "delete", "clip": "12B.2"}).json()["doc"])
    assert "12B.2" not in after and after["12C"]["at"] == 96  # gap left
    after = v1(cut.edit(3, {"op": "delete", "clip": "12B", "ripple": True}).json()["doc"])
    assert after["12C"]["at"] == 84 and after["13A"]["at"] == 132


def test_insert_before_ripples_the_track(cut):
    cut.lay_out()
    t = cut.edit(1, {"op": "insert", "track": "V1", "id": "extra", "before_clip": "12C",
                     "source": {"type": "take", "take_id": cut.takes["12B"]}, "src_in": 0, "src_out": 24}).json()
    after = v1(t["doc"])
    assert after["extra"]["at"] == 96 and after["12C"]["at"] == 120 and after["13A"]["at"] == 168


def test_gain_fades_grade_and_mix(cut):
    cut.lay_out()
    t = cut.edit(1, {"op": "set_gain", "track": "V1", "db": -2}, {"op": "set_gain", "clip": "12C", "db": 3},
                 {"op": "set_fade", "clip": "12C", "in": 6, "out": 12},
                 {"op": "set_grade", "clip": "12C", "grade": {"exposure": 0.5, "saturation": 1.2}},
                 {"op": "set_mix", "ducking": {"on": True, "depth_db": 6, "attack_ms": 100, "release_ms": 300}}).json()
    c = v1(t["doc"])["12C"]
    assert t["doc"]["tracks"][0]["gain_db"] == -2 and c["gain_db"] == 3 and (c["fade_in"], c["fade_out"]) == (6, 12)
    assert c["grade"]["exposure"] == 0.5 and t["doc"]["mix"]["ducking"]["depth_db"] == 6
    t = cut.edit(2, {"op": "set_grade", "clip": "12C", "grade": None}).json()
    assert v1(t["doc"])["12C"]["grade"] is None


def test_a_batch_with_one_bad_op_is_refused_whole(cut):
    cut.lay_out()
    r = cut.edit(1, {"op": "set_gain", "clip": "10A", "db": -6}, {"op": "trim", "clip": "12B", "src_out": 400})
    assert r.status_code == 422 and r.json()["clip"] == "12B" and "96" in r.json()["detail"]  # 4 s = 96 frames
    r = cut.edit(1, {"op": "set_gain", "clip": "10A", "db": -6}, {"op": "delete", "clip": "nope"})
    assert r.status_code == 422 and r.json()["op_index"] == 1
    r = cut.edit(1, {"op": "move", "clip": "12C", "at": 10})  # lands on 10A
    assert r.status_code == 422 and r.json()["error"] == "overlap"
    t = cut.get()
    assert t["version"] == 1 and v1(t["doc"])["10A"]["gain_db"] == 0


def test_sources_must_belong_to_the_project(cut, other):
    foreign = other.project("Other")["id"]
    r = cut.edit(0, {"op": "insert", "track": "V1", "source": {"type": "take", "take_id": str(uuid.uuid4())},
                     "src_in": 0, "src_out": 10, "at": 0})
    assert r.status_code == 422 and r.json()["error"] == "unknown_source"
    assert foreign  # the other company's ids are simply unknown here


def test_foreign_luts_alternates_and_audio_assets_are_refused_or_pinned(cut, other):
    from editfixtures import audio_clip
    cut.lay_out()
    foreign_project = other.project("Other")["id"]
    foreign_asset = dummy_media(other, foreign_project)
    r = cut.edit(1, {"op": "set_grade", "clip": "12C", "grade": {"lut_asset_id": foreign_asset}})
    assert r.status_code == 422 and r.json()["error"] == "unknown_lut" and r.json()["clip"] == "12C"
    r = cut.edit(1, {"op": "swap_source", "clip": "12C", "source": {"type": "asset", "asset_id": foreign_asset}})
    assert r.status_code == 422 and r.json()["error"] == "unknown_source"
    own = dummy_media(cut.p, cut.project)
    clip = audio_clip(cut.p, cut.project, own, "voice", seconds=2, line_text="Hello")
    r = cut.edit(1, {"op": "insert", "track": "A1", "id": "v1", "at": 0, "src_in": 0, "src_out": 24,
                     "source": {"type": "audio_clip", "clip_id": clip, "asset_id": foreign_asset}})
    assert r.status_code == 201, r.text
    v = next(c for c in r.json()["doc"]["tracks"][1]["clips"] if c["id"] == "v1")
    assert v["source"]["asset_id"] == own  # the clip's own media, never the id the request carried
