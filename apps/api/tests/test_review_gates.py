# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 3.1: gate rules, approver resolution and the require_open guard with the
gated-action registry. takes-and-edits registers its animate endpoint in the registry; until then a
stand-in gated endpoint registered here exercises the same path."""
import uuid

import pytest
from fastapi import APIRouter
from sqlalchemy import text

from peoplehelpers import new_member, uid
from reviewhelpers import scene
from studio.db import owner_engine
from studio.deps import DBDep
from studio.review import gates

STAND_IN = "test.animate_stand_in"


@pytest.fixture(scope="module", autouse=True)
def stand_in_endpoint():
    """A gated endpoint like takes-and-edits' animate: it calls require_open before anything else."""
    from studio.main import app
    from studio.review.routes import ItemView
    if STAND_IN not in gates.GATED_ACTIONS:
        router = APIRouter()

        @router.post("/api/test-only/keyframes/{keyframe_id}/animate")
        def animate(keyframe_id: uuid.UUID, auth: ItemView, db: DBDep) -> dict:
            gates.require_open(db, auth, STAND_IN, "keyframe", keyframe_id)
            return {"quoted": True}
        app.include_router(router)
        gates.gated_action(STAND_IN, "keyframe_before_animate", method="POST",
                           path="/api/test-only/keyframes/{subject_id}/animate")
    yield
    gates.GATED_ACTIONS.pop(STAND_IN, None)


def animate(p, kid):
    return p.client.post(f"/api/test-only/keyframes/{kid}/animate")


def approve(p, kid):
    r = p.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201, r.text


def set_stage_approver(project_id, user_id=None, role=None):
    with owner_engine().begin() as c:
        c.execute(text("update project_stages set approver_user_id = :u, approver_role = :r "
                       "where project_id = :p and kind = 'generation'"), {"u": user_id, "r": role, "p": project_id})


@pytest.fixture
def team(person):
    director = new_member(person, "director", "Dee Director")
    producer = new_member(person, "producer", "Pat Producer")
    artist = new_member(person, "artist", "Ari Artist")
    pid, sid, kid = scene(person)
    set_stage_approver(pid, user_id=uid(director))
    return {"owner": person, "director": director, "producer": producer, "artist": artist, "project": pid,
            "keyframe": kid}


def test_unsigned_keyframe_is_refused_with_gate_subject_version_approver(team):
    r = animate(team["artist"], team["keyframe"])
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "gate_blocked" and body["gate"] == "keyframe_before_animate"
    assert body["subject"] == {"kind": "keyframe", "id": team["keyframe"], "label": "Keyframe 12B v1"}
    assert body["version"]["id"] == team["keyframe"]
    assert body["approver"]["id"] == uid(team["director"]) and body["approver"]["name"] == "Dee Director"
    assert body["approver"]["role"] == "director" and body["approver"]["source"] == "stage"
    assert "Keyframe 12B v1" in body["detail"] and "Dee Director" in body["detail"]


def test_signed_by_the_approver_opens_it(team):
    approve(team["director"], team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 200


def test_approved_by_someone_else_stays_closed(team):
    approve(team["producer"], team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 409
    approve(team["director"], team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 200


def test_a_rejection_after_approval_closes_it_again(team):
    approve(team["director"], team["keyframe"])
    team["director"].client.post(f"/api/review/keyframe/{team['keyframe']}/verdict",
                                 json={"verdict": "rejected", "reason": "wrong_outfit"})
    assert animate(team["artist"], team["keyframe"]).status_code == 409


def test_role_approver_is_satisfied_by_any_holder_of_the_role(team):
    second = new_member(team["owner"], "director", "Second Director")
    r = team["producer"].client.put(f"/api/projects/{team['project']}/review-gates",
                                    json={"approver_role": "director"})
    assert r.status_code == 200, r.text
    assert r.json()["approver"]["role"] == "director" and r.json()["approver"]["source"] == "rule"
    approve(second, team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 200


def test_change_approver_to_a_second_director_is_logged(team):
    second = new_member(team["owner"], "director", "Second Director")
    r = team["producer"].client.put(f"/api/projects/{team['project']}/review-gates",
                                    json={"approver_user_id": uid(second)})
    assert r.status_code == 200 and r.json()["approver"]["name"] == "Second Director"
    approve(team["director"], team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 409
    approve(second, team["keyframe"])
    assert animate(team["artist"], team["keyframe"]).status_code == 200
    with owner_engine().connect() as c:
        summary = c.execute(text("select summary from activity where project_id = :p and item_type = 'review_gate'"),
                            {"p": team["project"]}).scalar()
    assert "Second Director" in summary
    assert team["director"].client.put(f"/api/projects/{team['project']}/review-gates",
                                       json={"enabled": False}).status_code == 403


def test_gate_off_allows(team):
    r = team["owner"].client.put(f"/api/projects/{team['project']}/review-gates", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert animate(team["artist"], team["keyframe"]).status_code == 200


def test_default_approver_is_the_generation_stage_then_the_owner(team):
    gs = team["owner"].client.get(f"/api/projects/{team['project']}/review-gates").json()
    assert gs[0]["approver"]["name"] == "Dee Director" and gs[0]["approver"]["source"] == "stage"
    set_stage_approver(team["project"])
    gs = team["owner"].client.get(f"/api/projects/{team['project']}/review-gates").json()
    assert gs[0]["approver"]["source"] == "owner" and gs[0]["approver"]["id"] == uid(team["owner"])


def test_solo_owner_approval_opens_it(person):
    _, _, kid = scene(person)
    assert animate(person, kid).status_code == 409
    approve(person, kid)
    assert animate(person, kid).status_code == 200


def test_approver_must_be_on_the_team(team, other):
    r = team["owner"].client.put(f"/api/projects/{team['project']}/review-gates",
                                 json={"approver_user_id": uid(other)})
    assert r.status_code == 400
    assert team["owner"].client.put(f"/api/projects/{team['project']}/review-gates",
                                    json={"approver_role": "client"}).status_code == 400


def test_registry_hits_every_gated_endpoint(team):
    """Every registered gated action refuses an unsigned subject with the same 409 body."""
    assert gates.GATED_ACTIONS
    for act in gates.GATED_ACTIONS.values():
        path = act.path.format(subject_id=team["keyframe"])
        body = {k: (v.format(subject_id=team["keyframe"]) if isinstance(v, str) else v)
                for k, v in (act.body or {}).items()}
        r = team["artist"].client.request(act.method, path, json=body or None)
        assert r.status_code == 409, (act.name, r.text)
        assert r.json()["error"] == "gate_blocked" and r.json()["gate"] == act.gate, act.name


def test_other_tenant_keyframe_is_404(team, other):
    assert animate(other, team["keyframe"]).status_code == 404
