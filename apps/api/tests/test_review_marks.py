# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 2.2 (and the needs-a-look half of 2.3): rejecting an approved keyframe marks the
takes made from it "needs a look", re-approval clears the marks, and marked takes appear in the queue.

Takes are rows of takes-and-edits' `takes` table. That change registers the `take` subject kind; until it
does, the fixture registers one the way it will (source keyframe = `takes.keyframe_id`)."""
import uuid

import pytest
from sqlalchemy import select, text

from reviewhelpers import scene
from studio.db import owner_engine, tenant_session
from studio.review import subjects


def _take_subject(t) -> subjects.Subject:
    return subjects.Subject(kind="take", id=t.id, project_id=t.project_id, shot_id=t.shot_id, media_id=t.media_id,
                            label=f"Take {t.n}{t.slot or ''}", state=t.state,
                            fps=float(t.fps) if t.fps else None,
                            duration=float(t.duration_s) if t.duration_s else None,
                            source_keyframe_id=t.keyframe_id, is_video=True, created_at=t.created_at,
                            lineage={"source_keyframe_id": str(t.keyframe_id) if t.keyframe_id else None,
                                     "seed": t.seed, "model": t.model_id})


@pytest.fixture(autouse=True)
def take_kind():
    from studio.takes.models import Take

    def load(db, i):
        t = db.get(Take, i)
        return _take_subject(t) if t else None

    def made_from(db, kind, i):
        if kind != "keyframe":
            return []
        return [_take_subject(t) for t in db.scalars(select(Take).where(Take.keyframe_id == i))]

    def list_project(db, project_id):
        return [_take_subject(t) for t in db.scalars(select(Take).where(Take.project_id == project_id,
                                                                         Take.state == "ready"))]
    before = subjects.kind_of("take")
    subjects.register("take", load, lambda db, auth, s: True, made_from=made_from, list_project=list_project)
    yield
    subjects._KINDS.pop("take", None)
    if before is not None:
        subjects._KINDS["take"] = before


def take(person, project_id, shot_id, keyframe_id, slot) -> str:
    with owner_engine().begin() as c:
        pair = c.execute(text("insert into take_pairs (company_id, project_id, shot_id, keyframe_id, pair_type) "
                              "values (:c, :p, :s, :k, 'take_whole') returning id") if slot == "A" else text("select :pair"),
                         {"c": person.company_id, "p": project_id, "s": shot_id, "k": keyframe_id,
                          "pair": take.pair}).scalar()
        take.pair = pair
        return str(c.execute(text(
            "insert into takes (company_id, project_id, shot_id, pair_id, slot, keyframe_id, model_id, provider_id, "
            "seed, state, fps, duration_s) values (:c, :p, :s, :pair, :slot, :k, 'mock:video', 'mock', :seed, "
            "'ready', 24, 5) returning id"),
            {"c": person.company_id, "p": project_id, "s": shot_id, "pair": pair, "slot": slot, "k": keyframe_id,
             "seed": 10 if slot == "A" else 11}).scalar())


take.pair = None


def verdict(p, kind, sid, **body):
    r = p.client.post(f"/api/review/{kind}/{sid}/verdict", json=body)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def animated(person):
    pid, sid, kid = scene(person)
    verdict(person, "keyframe", kid, verdict="approved")
    a, b = take(person, pid, sid, kid, "A"), take(person, pid, sid, kid, "B")
    for t in (a, b):
        verdict(person, "take", t, verdict="approved")
    return pid, kid, a, b


def marks(person, kind, sid):
    return person.client.get(f"/api/review/{kind}/{sid}").json()["marks"]


def test_rejecting_an_approved_keyframe_marks_both_takes(person, animated):
    pid, kid, a, b = animated
    with owner_engine().connect() as c:
        before = c.execute(text("select id, state, needs_look, media_id from takes where id in (:a, :b) order by id"),
                           {"a": a, "b": b}).all()
    got = verdict(person, "keyframe", kid, verdict="rejected", reason="wrong_outfit")
    assert sorted(got["marked"]) == sorted([f"take:{a}", f"take:{b}"])
    for t in (a, b):
        m = marks(person, "take", t)
        assert len(m) == 1 and m[0]["mark"] == "needs_look" and m[0]["because_id"] == kid
        assert m[0]["because_label"] == "Keyframe 12B v1"
        assert person.client.get(f"/api/review/take/{t}").json()["current"]["verdict"] == "approved"
    with owner_engine().connect() as c:  # the takes themselves are not changed or deleted
        after = c.execute(text("select id, state, needs_look, media_id from takes where id in (:a, :b) order by id"),
                          {"a": a, "b": b}).all()
    assert before == after
    queue = person.client.get(f"/api/projects/{pid}/review-queue").json()["items"]
    marked = {i["subject"]["id"]: i for i in queue if i["subject"]["kind"] == "take"}
    assert set(marked) == {a, b} and marked[a]["needs_look"][0]["because_id"] == kid


def test_re_approval_clears_the_marks(person, animated):
    pid, kid, a, b = animated
    verdict(person, "keyframe", kid, verdict="rejected", reason="wrong_outfit")
    verdict(person, "keyframe", kid, verdict="approved")
    assert marks(person, "take", a) == [] and marks(person, "take", b) == []
    queue = person.client.get(f"/api/projects/{pid}/review-queue").json()["items"]
    assert not [i for i in queue if i["subject"]["kind"] == "take"]
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from review_marks where cleared_at is not null and because_id = :k"),
                          {"k": kid}).scalar() == 2


def test_rejecting_a_keyframe_never_approved_marks_nothing(person):
    pid, sid, kid = scene(person)
    t = take(person, pid, sid, kid, "A")
    assert verdict(person, "keyframe", kid, verdict="rejected", reason="face_morph")["marked"] == []
    assert marks(person, "take", t) == []


def test_take_with_fps_and_duration_resolves(person, animated):
    _, kid, a, _ = animated
    sub = person.client.get(f"/api/review/take/{a}").json()["subject"]
    assert (sub["fps"], sub["duration"], sub["source_keyframe_id"]) == (24.0, 5.0, kid)
    assert uuid.UUID(sub["id"])
