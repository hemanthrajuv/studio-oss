# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 3: gate checklists, passing and reopening, require_passed and needs-a-look."""
import pytest
from fastapi import HTTPException

from conftest import Person
from peoplehelpers import new_member, uid
from projecthelpers import activity_rows, stage, stages
from studio.db import tenant_session
from studio.projects import gates, registry

CHECKS = ["Logline written", "Tone agreed", "Runtime agreed"]


@pytest.fixture
def fake_premise(monkeypatch):
    """A fake premise kind: a 3-box checklist, a requirement and versions the test controls."""
    from studio.projects import catalog
    monkeypatch.setitem(catalog.FALLBACK_CHECKLISTS, "premise", CHECKS)
    monkeypatch.setattr(catalog, "CHECKLISTS_DIR", catalog.HERE / "no-such-dir")
    state = {"approved": 2, "unmet": []}
    with registry.isolated("premise"):
        registry.replace_requirements("premise", [lambda db, p: list(state["unmet"])])
        registry.gate_snapshot("premise", lambda db, p: {"premise:1": state["approved"]})
        yield state


@pytest.fixture
def team(person, fake_premise):
    producer = new_member(person, "producer", "Paula")
    director = new_member(person, "director", "Daniel")
    writer = new_member(person, "artist", "Wren")
    project = person.project("Gated film")
    return person, producer, director, writer, project


def url(project, s, tail=""):
    return f"/api/projects/{project['id']}/stages/{s['id']}{tail}"


def tick_all(who, project, s):
    for i in range(len(s["checklist"])):
        assert who.client.put(url(project, s, f"/checks/{i}"), json={"checked": True}).status_code == 200


# --- approver rule -------------------------------------------------------------------------------

def test_named_approver_only(team):
    owner, producer, director, _, project = team
    script = stage(owner, project["id"], "script")
    r = producer.client.patch(url(project, script), json={"approver_user_id": uid(director)})
    assert r.status_code == 200 and r.json()["approver_name"] == "Daniel"
    r = producer.client.post(url(project, script, "/pass"), json={})
    assert r.status_code == 403 and "Daniel" in r.json()["detail"]


def test_role_approver(team):
    owner, producer, director, _, project = team
    premise = stage(director, project["id"], "premise")
    assert premise["approver_role"] == "director" and premise["can_pass"]
    assert not stage(producer, project["id"], "premise")["can_pass"]
    tick_all(director, project, premise)
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "passed" and r.json()["passes"][0]["passed_by_name"] == "Daniel"


def test_owner_can_pass_any_gate(team):
    owner, _, _, _, project = team
    premise = stage(owner, project["id"], "premise")
    tick_all(owner, project, premise)
    assert owner.client.post(url(project, premise, "/pass"), json={}).status_code == 200


def test_artist_lacks_gates_approve(team):
    owner, _, _, writer, project = team
    premise = stage(owner, project["id"], "premise")
    r = writer.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 403 and r.json()["permission"] == "gates.approve"


# --- checklist -----------------------------------------------------------------------------------

def test_tick_records_who_and_when(team):
    owner, _, _, writer, project = team
    premise = stage(owner, project["id"], "premise")
    assert premise["checklist"] == CHECKS
    r = writer.client.put(url(project, premise, "/checks/1"), json={"checked": True})
    assert r.status_code == 200, r.text
    assert r.json()["checked"] and r.json()["by_name"] == "Wren" and r.json()["at"]
    c = stage(owner, project["id"], "premise")["checks"][1]
    assert c["label"] == "Tone agreed" and c["checked"] and c["by"] == uid(writer)
    assert writer.client.put(url(project, premise, "/checks/9"), json={"checked": True}).status_code == 404
    assert activity_rows(project["id"])[-1]["verb"] == "ticked"


def test_client_cannot_tick(team):
    owner, _, _, _, project = team
    client = new_member(owner, "client", "Cleo")
    premise = stage(owner, project["id"], "premise")
    r = client.client.put(url(project, premise, "/checks/0"), json={"checked": True})
    assert r.status_code == 404  # a client without a role on the project does not see it


# --- requirements, pass, approve anyway ----------------------------------------------------------

def test_unmet_requirement_refused(team, fake_premise):
    owner, _, director, _, project = team
    fake_premise["unmet"] = ["The premise needs an approved version."]
    premise = stage(director, project["id"], "premise")
    assert premise["unmet"] == ["The premise needs an approved version."]
    tick_all(director, project, premise)
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 409 and r.json()["error"] == "unmet"
    assert "the premise needs an approved version" in r.json()["detail"].lower()


def test_complete_checklist_pass_records_versions(team):
    owner, _, director, _, project = team
    premise = stage(director, project["id"], "premise")
    tick_all(director, project, premise)
    r = director.client.post(url(project, premise, "/pass"), json={})
    p = r.json()["passes"][0]
    assert p["anyway"] is False and p["open_checks"] == [] and p["approved_versions"] == {"premise:1": 2}
    entry = activity_rows(project["id"])[-1]
    assert entry["verb"] == "passed" and entry["item_type"] == "gate" and entry["actor_id"] is not None


def test_open_boxes_without_anyway_409(team):
    owner, _, director, _, project = team
    premise = stage(director, project["id"], "premise")
    director.client.put(url(project, premise, "/checks/0"), json={"checked": True})
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 409 and r.json()["error"] == "open_checks"
    assert r.json()["open"] == ["Tone agreed", "Runtime agreed"]


def test_approve_anyway_needs_reason_and_records_it(team):
    owner, _, director, _, project = team
    premise = stage(director, project["id"], "premise")
    director.client.put(url(project, premise, "/checks/0"), json={"checked": True})
    r = director.client.post(url(project, premise, "/pass"), json={"anyway": True, "reason": "  "})
    assert r.status_code == 422
    r = director.client.post(url(project, premise, "/pass"), json={"anyway": True, "reason": "client deadline"})
    assert r.status_code == 200, r.text
    p = r.json()["passes"][0]
    assert p["anyway"] and p["reason"] == "client deadline" and p["open_checks"] == ["Tone agreed", "Runtime agreed"]
    assert r.json()["state"] == "passed"


# --- require_passed, needs a look, reopen ---------------------------------------------------------

def require(owner, project, kind):
    with tenant_session(owner.company_id) as db:
        gates.require_passed(db, project["id"], kind)


def test_closed_gate_409_names_it(team):
    owner, _, director, _, project = team
    with pytest.raises(gates.GateClosed) as e:
        require(owner, project, "script")
    assert e.value.gate == "Gate A" and e.value.status_code == 409
    assert e.value.extra["gate"] == "Gate A"
    require(owner, project, "premise")  # a stage's own gate never blocks work inside it
    script = stage(owner, project["id"], "script")
    assert script["locked"] and script["waiting_for"] == "Gate A"
    premise = stage(director, project["id"], "premise")
    tick_all(director, project, premise)
    director.client.post(url(project, premise, "/pass"), json={})
    require(owner, project, "script")
    assert not stage(owner, project["id"], "script")["locked"]


def test_music_video_treatment_opens_next_stage(person, fake_premise):
    p = person.client.post("/api/projects", json={"title": "MV", "template": "music-video"}).json()
    with pytest.raises(gates.GateClosed):
        require(person, p, "music")
    with pytest.raises(gates.GateClosed) as e:  # no script stage: canonical order finds Gate A
        require(person, p, "script")
    assert e.value.gate == "Gate A"
    treatment = stage(person, p["id"], "premise")
    tick_all(person, p, treatment)
    assert person.client.post(url(p, treatment, "/pass"), json={}).status_code == 200
    require(person, p, "music")
    require(person, p, "script")


def test_removed_stage_skipped(team):
    owner, producer, director, _, project = team
    script = stage(owner, project["id"], "script")
    assert producer.client.delete(url(project, script)).status_code == 204
    premise = stage(director, project["id"], "premise")
    tick_all(director, project, premise)
    director.client.post(url(project, premise, "/pass"), json={})
    require(owner, project, "breakdown")  # Gate B's stage was removed: Gate A is the nearest


def test_needs_a_look_and_repass(team, fake_premise):
    owner, _, director, _, project = team
    premise = stage(director, project["id"], "premise")
    tick_all(director, project, premise)
    director.client.post(url(project, premise, "/pass"), json={})
    fake_premise["approved"] = 3  # a new premise version is approved after Gate A passed on version 2
    s = stage(director, project["id"], "premise")
    assert s["state"] == "needs_look" and s["needs_look"] == ["premise:1"]
    require(owner, project, "script")  # stages after it stay open
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 200 and r.json()["state"] == "passed"
    assert len(r.json()["passes"]) == 2 and r.json()["passes"][0]["approved_versions"] == {"premise:1": 3}
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 409 and r.json()["error"] == "already_passed"


def test_reopen_closes_later_stages(team):
    owner, _, director, _, project = team
    premise = stage(director, project["id"], "premise")
    tick_all(director, project, premise)
    director.client.post(url(project, premise, "/pass"), json={})
    assert director.client.post(url(project, premise, "/reopen"), json={"reason": ""}).status_code == 422
    r = director.client.post(url(project, premise, "/reopen"), json={"reason": "ending changes"})
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "open" and r.json()["passes"][0]["reopen_reason"] == "ending changes"
    with pytest.raises(gates.GateClosed):
        require(owner, project, "script")
    assert director.client.post(url(project, premise, "/reopen"), json={"reason": "again"}).status_code == 409
    # passing again opens it; the reopened pass stays on record
    r = director.client.post(url(project, premise, "/pass"), json={})
    assert r.status_code == 200 and len(r.json()["passes"]) == 2
    require(owner, project, "script")


def test_gate_closed_http_body(team):
    """GateClosed renders as 409 {error: gate_closed, gate, stage_id} through the app's handler."""
    from fastapi.testclient import TestClient
    from studio.main import create_app
    app = create_app()
    owner, _, _, _, project = team

    @app.get("/api/_probe_gate/{pid}")
    def probe(pid: str):
        with tenant_session(owner.company_id) as db:
            gates.require_passed(db, pid, "script")
    c = TestClient(app)
    r = c.get(f"/api/_probe_gate/{project['id']}")
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "gate_closed" and body["gate"] == "Gate A"
    assert body["stage_id"] == stage(owner, project["id"], "premise")["id"]
