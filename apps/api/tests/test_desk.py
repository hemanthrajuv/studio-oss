# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 6: the project desk and the home page."""
import uuid

import pytest

from peoplehelpers import new_member, uid
from projecthelpers import stage
from studio import usage
from studio.db import tenant_session
from studio.projects import registry

CHECKS = ["Logline written", "Tone agreed"]


@pytest.fixture
def premise(monkeypatch):
    """Premise with a two-box checklist, no requirements, and an approved version the test controls."""
    from studio.projects import catalog
    monkeypatch.setitem(catalog.FALLBACK_CHECKLISTS, "premise", CHECKS)
    monkeypatch.setattr(catalog, "CHECKLISTS_DIR", catalog.HERE / "no-such-dir")
    state = {"approved": 1}
    with registry.isolated():
        registry.replace_requirements("premise", [])
        registry.gate_snapshot("premise", lambda db, p: {"premise:1": state["approved"]})
        yield state


def desk(who, project):
    r = who.client.get(f"/api/projects/{project['id']}/desk")
    assert r.status_code == 200, r.text
    return r.json()


def pass_gate(who, project, kind="premise"):
    s = stage(who, project["id"], kind)
    for i in range(len(s["checklist"])):
        assert who.client.put(f"/api/projects/{project['id']}/stages/{s['id']}/checks/{i}",
                              json={"checked": True}).status_code == 200
    r = who.client.post(f"/api/projects/{project['id']}/stages/{s['id']}/pass", json={})
    assert r.status_code == 200, r.text


def add_task(who, project, kind, **body):
    s = stage(who, project["id"], kind)
    r = who.client.post(f"/api/projects/{project['id']}/tasks", json={"title": "T", "stage_id": s["id"], **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_new_project_desk(person, premise):
    project = person.project("Night Swim")
    d = desk(person, project)
    assert d["title"] == "Night Swim" and d["stage"]["kind"] == "premise" and d["progress"] == 0
    assert d["next"] == {"text": "Pass Gate A (Premise)", "link": f"/p/{project['id']}", "kind": "approve"}
    script = next(s for s in d["stages"] if s["kind"] == "script")
    assert script["locked"] and script["waiting_for"] == "Gate A" and not script["current"]
    assert d["activity"] and d["activity"][0]["item_type"] in ("project", "stage")


def test_needs_a_look_outranks_overdue_task(person, premise):
    project = person.project("Night Swim")
    pass_gate(person, project)
    add_task(person, project, "script", title="Overdue", due_on="2020-01-01", assignee_id=uid(person))
    d = desk(person, project)
    assert d["next"]["kind"] == "task" and d["next"]["text"] == "Overdue"
    assert d["stage"]["kind"] == "script" and d["progress"] > 0
    premise["approved"] = 2  # the approved premise changed after the pass
    d = desk(person, project)
    assert d["next"]["kind"] == "needs_look" and "Gate A" in d["next"]["text"]
    assert next(s for s in d["stages"] if s["kind"] == "premise")["state"] == "needs_look"


def test_blocked_task_names_its_gate(person, premise):
    project = person.project("Night Swim")
    t = add_task(person, project, "breakdown", title="Tag props")
    d = desk(person, project)
    assert d["blocked"] == [{"text": "Tag props", "gate": "Gate B", "link": f"/p/{project['id']}/board",
                             "task_id": t["id"]}]


def test_default_action_opens_the_stage(person):
    project = person.project("Plain")
    with registry.isolated():
        registry.replace_requirements("premise", [lambda db, p: ["Needs a premise."]])
        registry._STEPS.pop("premise", None)
        d = desk(person, project)
    assert d["next"] == {"text": "Open Premise", "link": f"/p/{project['id']}/premise", "kind": "open_stage"}


def test_budget_warning_on_desk_and_home(person):
    project = person.project("Pricey")
    person.client.put(f"/api/projects/{project['id']}/budget", json={"credits_usd": 10, "gpu_hours": None})
    with tenant_session(person.company_id) as db:
        usage.record(db, company_id=person.company_id, project_id=project["id"], source="llm", provider="fake",
                     model="m", cost_usd=9, ref_kind="test", ref_id=uuid.uuid4())
    w = desk(person, project)["budget_warning"]
    assert w == {"metric": "credits", "threshold": 80, "percent": 90, "scope": "project", "stage_name": None}
    h = person.client.get("/api/home").json()
    assert any(n["kind"] == "budget" and "90%" in n["text"] for n in h["needs_you"])


def test_home_lists_projects_and_needs(person, premise):
    a = person.project("First")
    b = person.project("Second")
    add_task(person, b, "premise", title="Write it", due_on="2026-12-12", assignee_id=uid(person))
    h = person.client.get("/api/home").json()
    assert [p["title"] for p in h["projects"]] == ["Second", "First"]
    assert all(p["next"] for p in h["projects"]) and h["projects"][0]["stage_name"] == "Premise"
    kinds = [(n["kind"], n["project_title"]) for n in h["needs_you"]]
    assert kinds[0] == ("task", "Second") and ("gate", "First") in kinds


def test_client_home_and_reduced_desk(person, premise):
    client = new_member(person, "client", "Cleo")
    mine = person.project("Shared with Cleo")
    person.project("Not shared")
    r = person.client.post(f"/api/projects/{mine['id']}/members", json={"user_id": uid(client), "role": "client"})
    assert r.status_code == 201, r.text
    h = client.client.get("/api/home").json()
    assert [p["title"] for p in h["projects"]] == ["Shared with Cleo"]
    assert h["projects"][0]["next"] is None and h["needs_you"] == []
    d = desk(client, mine)
    assert d["stages"] and d["next"] is None and d["activity"] == [] and d["blocked"] == []
