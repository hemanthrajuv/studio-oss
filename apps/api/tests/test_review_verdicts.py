# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 1.2, 1.3, 2.1, 2.3: the subject resolver, the review permissions, verdicts with
flags, and the review queue."""
import uuid

import pytest
from sqlalchemy import text

from peoplehelpers import new_member
from reviewhelpers import keyframe, scene, shot
from studio.db import owner_engine, tenant_session
from studio.people.permissions import PERMISSIONS, Role
from studio.review import events, subjects


def verdict(p, kind, sid, **body):
    return p.client.post(f"/api/review/{kind}/{sid}/verdict", json=body)


# --- 1.2 subjects -----------------------------------------------------------------------------------

def test_resolver_returns_project_shot_media_and_lineage(person):
    pid, sid, kid = scene(person)
    with tenant_session(person.company_id) as db:
        s = subjects.load(db, "keyframe", uuid.UUID(kid))
    assert (str(s.project_id), str(s.shot_id)) == (pid, sid)
    assert s.media_id is not None and s.fps is None and s.duration is None and not s.is_video
    assert s.lineage["seed"] == 101 and s.lineage["model"] == "mock:image"
    assert s.lineage["presets"][0]["phrase"] == "low angle, lens at waist height"
    assert s.label == "Keyframe 12B v1"


def test_resolver_404_for_another_tenant_and_unknown_kind(person, other):
    _, _, kid = scene(person)
    for kind in ("keyframe", "nonsense", "take"):
        r = other.client.get(f"/api/review/{kind}/{kid}")
        assert r.status_code == 404, (kind, r.text)
    assert other.client.get("/api/review/keyframe/not-a-uuid").status_code == 404
    assert person.client.get(f"/api/review/keyframe/{kid}").status_code == 200


def test_registered_take_kind_resolves(person):
    """takes-and-edits registers `take`; a registration with its loader resolves through the same path."""
    pid, sid, kid = scene(person)
    fake_take = uuid.uuid4()

    def load(db, i):
        if i != fake_take:
            return None
        return subjects.Subject(kind="take", id=i, project_id=uuid.UUID(pid), shot_id=uuid.UUID(sid), media_id=None,
                                label="Take 12B A", fps=24.0, duration=5.0, source_keyframe_id=uuid.UUID(kid),
                                is_video=True, lineage={"seed": 7, "source_keyframe_id": kid})
    before = subjects.kind_of("take")
    subjects.register("take", load, lambda db, auth, s: True)
    try:
        r = person.client.get(f"/api/review/take/{fake_take}")
        assert r.status_code == 200, r.text
        sub = r.json()["subject"]
        assert (sub["fps"], sub["duration"], sub["source_keyframe_id"], sub["is_video"]) == (24.0, 5.0, kid, True)
        assert person.client.get(f"/api/review/take/{uuid.uuid4()}").status_code == 404
    finally:
        subjects._KINDS.pop("take", None)
        if before is not None:
            subjects._KINDS["take"] = before


# --- 1.3 permissions --------------------------------------------------------------------------------

# column order O P D A E R C
TABLE = """
review.verdict         1110010
review.queue.view      1111110
review.gates.manage    1100000
review.clients.manage  1100000
review.autocheck.run   1110010
"""


def test_review_permissions_per_role():
    import studio.review.perms  # noqa: F401
    for line in TABLE.strip().splitlines():
        name, bits = line.split()
        assert PERMISSIONS[name] == frozenset(r for r, b in zip(Role, bits) if b == "1"), name


# --- 2.1 verdicts -----------------------------------------------------------------------------------

def test_approve_records_who_and_when(person):
    _, _, kid = scene(person)
    r = verdict(person, "keyframe", kid, verdict="approved")
    assert r.status_code == 201, r.text
    got = person.client.get(f"/api/review/keyframe/{kid}").json()
    assert got["current"]["verdict"] == "approved" and got["current"]["by"]["name"] == person.name
    assert got["flags"] == [] and len(got["history"]) == 1


def test_reject_with_a_reason_creates_a_flag_with_lineage(person):
    pid, sid, kid = scene(person)
    seen = []
    fn = events.on("flag_created", seen.append)
    try:
        r = verdict(person, "keyframe", kid, verdict="rejected", reason="looks_at_lens")
    finally:
        events.off("flag_created", fn)
    assert r.status_code == 201, r.text
    flag = r.json()["flag"]
    assert flag["reason"] == "looks_at_lens" and flag["reason_label"] == "Looks at the lens"
    assert flag["subject_id"] == kid and flag["shot_id"] == sid and flag["by"]["name"] == person.name
    assert flag["lineage"]["seed"] == 101 and flag["lineage"]["prompt_typed"] == "Nell lifts the safety lamp"
    assert flag["model"] == "mock:image"
    assert seen and seen[0]["flag_id"] == flag["id"]
    with owner_engine().connect() as c:
        row = c.execute(text("select verb, summary from activity where project_id = :p and item_id = :k"),
                        {"p": pid, "k": kid}).one()
    assert row.verb == "rejected" and "looks at the lens" in row.summary


def test_other_without_a_note_is_refused(person):
    _, _, kid = scene(person)
    r = verdict(person, "keyframe", kid, verdict="rejected", reason="other", note="  ")
    assert r.status_code == 400 and r.json()["error"] == "note_required"
    assert verdict(person, "keyframe", kid, verdict="rejected").json()["error"] == "reason_required"
    assert verdict(person, "keyframe", kid, verdict="rejected", reason="ugly").status_code == 400
    assert verdict(person, "keyframe", kid, verdict="rejected", reason="other", note="hand clips").status_code == 201


def test_change_of_mind_keeps_history(person):
    _, _, kid = scene(person)
    flag_id = verdict(person, "keyframe", kid, verdict="rejected", reason="wrong_outfit").json()["flag"]["id"]
    verdict(person, "keyframe", kid, verdict="approved")
    got = person.client.get(f"/api/review/keyframe/{kid}").json()
    assert got["current"]["verdict"] == "approved"
    assert [h["verdict"] for h in got["history"]] == ["approved", "rejected"]
    assert got["history"][1]["reason"] == "wrong_outfit" and got["history"][1]["flag_id"] == flag_id
    assert [f["id"] for f in got["flags"]] == [flag_id]


def test_snapshot_unchanged_after_a_preset_edit(person):
    _, _, kid = scene(person)
    flag_id = verdict(person, "keyframe", kid, verdict="rejected", reason="wrong_scale").json()["flag"]["id"]
    with owner_engine().begin() as c:  # the preset text the keyframe was made with changes afterwards
        c.execute(text("update keyframes set chips = jsonb_build_array(jsonb_build_object('key', 'house/low-angle', "
                       "'phrase', 'EDITED')) where id = :k"), {"k": kid})
        c.execute(text("update preset_entries set phrase = 'EDITED' where pack_id = 'house'"))
    flag = next(f for f in person.client.get(f"/api/review/keyframe/{kid}").json()["flags"] if f["id"] == flag_id)
    assert flag["lineage"]["presets"][0]["phrase"] == "low angle, lens at waist height"


@pytest.mark.parametrize("role,code", [("artist", 403), ("editor", 403), ("reviewer", 201), ("director", 201)])
def test_who_may_give_a_verdict(person, role, code):
    _, _, kid = scene(person)
    m = new_member(person, role)
    r = verdict(m, "keyframe", kid, verdict="rejected", reason="face_morph")
    assert r.status_code == code, r.text
    if code == 403:
        assert r.json()["permission"] == "review.verdict"
        with owner_engine().connect() as c:
            assert c.execute(text("select count(*) from review_verdicts where subject_id = :k"),
                             {"k": kid}).scalar() == 0
            assert c.execute(text("select count(*) from review_flags where subject_id = :k"),
                             {"k": kid}).scalar() == 0


def test_a_new_version_starts_unreviewed(person):
    pid, sid, kid = scene(person)
    verdict(person, "keyframe", kid, verdict="approved")
    child = keyframe(person, pid, sid, n=2, seed=202, parent_id=kid)
    assert person.client.get(f"/api/review/keyframe/{child}").json()["current"] is None


# --- 2.3 queue and flags ----------------------------------------------------------------------------

def test_queue_lists_unreviewed_by_shot_and_likely_fails_first(person):
    pid = person.project("Queue")["id"]
    s1, s2 = shot(person, pid, "1A"), shot(person, pid, "2A")
    with tenant_session(person.company_id) as db:
        db.execute(text("update shots set position = 1 where id = :s"), {"s": s1})
        db.execute(text("update shots set position = 2 where id = :s"), {"s": s2})
    k2 = keyframe(person, pid, s2, seed=1)
    k1 = keyframe(person, pid, s1, seed=2)
    k1b = keyframe(person, pid, s1, n=2, seed=3)
    done = keyframe(person, pid, s1, n=3, seed=4)
    keyframe(person, pid, s1, n=4, seed=5, state="running")
    verdict(person, "keyframe", done, verdict="approved")
    with owner_engine().begin() as c:  # an automatic check that failed k2
        c.execute(text("insert into auto_checks (company_id, project_id, subject_kind, subject_id, status, rubric_key, "
                       "rubric_version, score, passed) values (:c, :p, 'keyframe', :k, 'done', 'keyframe-basics', 1, "
                       "0.3, false)"), {"c": person.company_id, "p": pid, "k": k2})
    r = person.client.get(f"/api/projects/{pid}/review-queue")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["subject"]["id"] for i in items] == [k2, k1, k1b]
    assert items[0]["likely_fails"] and items[0]["shot_code"] == "2A" and not items[1]["likely_fails"]


def test_flags_list_and_queue_permission(person):
    pid, _, kid = scene(person)
    verdict(person, "keyframe", kid, verdict="rejected", reason="continuity")
    flags = person.client.get(f"/api/projects/{pid}/flags").json()
    assert [f["reason"] for f in flags] == ["continuity"]
    client = new_member(person, "client")
    assert person.client.post(f"/api/projects/{pid}/members", json={"user_id": client.me["user"]["id"],
                                                                     "role": "client"}).status_code in (200, 201)
    assert client.client.get(f"/api/projects/{pid}/review-queue").status_code == 403
    assert client.client.get(f"/api/projects/{pid}/flags").status_code == 403
