# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 1: templates, a project's stages and house templates."""
import uuid

import pytest
from alembic import command
from sqlalchemy import text

from conftest import Person, alembic_config
from peoplehelpers import new_member, uid
from projecthelpers import activity_rows, stage, stages
from studio.db import owner_engine
from studio.projects import catalog, registry

SHORT_FILM = ["Premise", "Script", "Breakdown", "Pre-production", "References", "Generation", "Review",
              "Edit", "Delivery"]


# --- 1.1 migration -------------------------------------------------------------------------------

def test_existing_project_gets_short_film_stages(database, person):
    """A project made before migration 0003_1 gets the nine short film stages."""
    cfg = alembic_config()
    try:
        command.downgrade(cfg, "0002_1")
        with owner_engine().begin() as c:
            pid = c.execute(text("insert into projects (company_id, org_id, title) values (:c, :o, 'Old') "
                                 "returning id"), {"c": person.company_id, "o": person.org_id}).scalar_one()
    finally:
        command.upgrade(cfg, "head")
    with owner_engine().connect() as c:
        rows = c.execute(text("select kind, name, position, gate, approver_role::text, checklist "
                              "from project_stages where project_id = :p order by position"), {"p": pid}).all()
        key = c.execute(text("select template_key from projects where id = :p"), {"p": pid}).scalar_one()
    assert [r.name for r in rows] == SHORT_FILM
    assert [r.position for r in rows] == list(range(9))
    assert rows[0].gate == "Gate A" and rows[0].approver_role == "director" and rows[0].checklist == []
    assert key == "short-film"
    assert len(stages(person, str(pid))) == 9


# --- 1.3 create from a template ------------------------------------------------------------------

def test_templates_list_builtins_first(person):
    r = person.client.get("/api/project-templates")
    assert r.status_code == 200
    ids = [t["id"] for t in r.json()]
    assert ids[:4] == ["short-film", "ad", "music-video", "episode"]
    mv = r.json()[2]
    assert mv["builtin"] and [s["kind"] for s in mv["stages"]][:2] == ["premise", "music"]


def test_solo_create_with_title_only(person):
    p = person.project("Solo film")
    assert p["template_key"] == "short-film"
    got = stages(person, p["id"])
    assert [s["name"] for s in got] == SHORT_FILM
    for s in got:
        if s["gate"]:
            assert s["approver_user_id"] == uid(person) and s["approver_role"] is None
            assert s["approver_name"] == person.name and s["can_pass"]
    premise = got[0]
    assert premise["checklist"] == catalog.load_checklist("premise")
    assert [c["label"] for c in premise["checks"]] == premise["checklist"]
    assert activity_rows(p["id"])[0]["verb"] == "created"


def test_ad_project_gets_ad_stages(person):
    new_member(person, "producer")  # team mode: approvers stay roles
    r = person.client.post("/api/projects", json={"title": "Spot", "template": "ad"})
    assert r.status_code == 201, r.text
    got = stages(person, r.json()["id"])
    ad = catalog.builtin_templates()["ad"]["stages"]
    assert [(s["kind"], s["name"], s["gate"], s["approver_role"]) for s in got] == \
        [(s["kind"], s["name"], s["gate"], (s["approver"] or {}).get("role")) for s in ad]
    assert got[0]["checklist"] == catalog.load_checklist("premise")


def test_episode_settings(person):
    r = person.client.post("/api/projects", json={"title": "Ep 1", "template": "episode"})
    assert r.json()["settings"] == {"runtime_minutes": 22}


def test_unknown_template_422(person):
    r = person.client.post("/api/projects", json={"title": "X", "template": "western"})
    assert r.status_code == 422 and r.json()["error"] == "unknown_template"


# --- 1.4 editing a project's stages --------------------------------------------------------------

@pytest.fixture
def team(person):
    """person (owner) with a producer and a director; a short film project in team mode."""
    producer = new_member(person, "producer", "Paula")
    director = new_member(person, "director", "Daniel")
    project = person.project("Team film")
    return person, producer, director, project


def test_director_renames_premise(team):
    owner, producer, director, project = team
    premise = stage(owner, project["id"], "premise")
    r = director.client.patch(f"/api/projects/{project['id']}/stages/{premise['id']}", json={"name": "Concept"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Concept" and r.json()["kind"] == "premise"
    assert stages(owner, project["id"])[0]["name"] == "Concept"
    assert activity_rows(project["id"])[-1]["summary"] == "Daniel renamed Premise to Concept"
    # a director may rename but not change the approver
    r = director.client.patch(f"/api/projects/{project['id']}/stages/{premise['id']}",
                              json={"approver_role": "producer"})
    assert r.status_code == 403 and r.json()["permission"] == "stages.edit"


def test_kind_cannot_change(team):
    owner, producer, _, project = team
    premise = stage(owner, project["id"], "premise")
    r = producer.client.patch(f"/api/projects/{project['id']}/stages/{premise['id']}", json={"kind": "script"})
    assert r.status_code == 422


def test_remove_empty_stage(team):
    owner, producer, _, project = team
    refs = stage(owner, project["id"], "references")
    r = producer.client.delete(f"/api/projects/{project['id']}/stages/{refs['id']}")
    assert r.status_code == 204, r.text
    names = [s["name"] for s in stages(owner, project["id"])]
    assert names == [n for n in SHORT_FILM if n != "References"]
    assert names.index("Generation") == names.index("Pre-production") + 1
    assert [s["position"] for s in stages(owner, project["id"])] == list(range(8))


def test_director_cannot_remove_stage(team):
    owner, _, director, project = team
    refs = stage(owner, project["id"], "references")
    r = director.client.delete(f"/api/projects/{project['id']}/stages/{refs['id']}")
    assert r.status_code == 403 and r.json()["permission"] == "stages.edit"


def test_remove_stage_with_work_refused(team):
    owner, producer, _, project = team
    script = stage(owner, project["id"], "script")
    with registry.isolated():
        registry.stage_items("script", lambda db, p: ["2 script drafts"])
        r = producer.client.delete(f"/api/projects/{project['id']}/stages/{script['id']}")
        assert r.status_code == 409
        body = r.json()
        assert body["error"] == "stage_not_empty" and body["items"] == ["2 script drafts"]
        assert "2 script drafts" in body["detail"]
        target = stage(owner, project["id"], "premise")
        r = producer.client.delete(f"/api/projects/{project['id']}/stages/{script['id']}",
                                   params={"move_tasks_to": target["id"]})
        assert r.status_code == 204
    assert "script" not in [s["kind"] for s in stages(owner, project["id"])]


def test_remove_stage_with_tasks(team):
    owner, producer, _, project = team
    with owner_engine().connect() as c:
        if not c.execute(text("select to_regclass('tasks') is not null")).scalar_one():
            pytest.skip("tasks table not migrated yet (projects-and-board group 4)")
    script = stage(owner, project["id"], "script")
    premise = stage(owner, project["id"], "premise")
    r = producer.client.post(f"/api/projects/{project['id']}/tasks", json={"title": "Draft", "stage_id": script["id"]})
    assert r.status_code == 201, r.text
    r = producer.client.delete(f"/api/projects/{project['id']}/stages/{script['id']}")
    assert r.status_code == 409 and r.json()["tasks"] == 1 and "1 task" in r.json()["detail"]
    r = producer.client.delete(f"/api/projects/{project['id']}/stages/{script['id']}",
                               params={"move_tasks_to": premise["id"]})
    assert r.status_code == 204
    assert stage(owner, project["id"], "premise")["task_count"] == 1


def test_add_and_reorder(team):
    owner, producer, _, project = team
    first = stages(owner, project["id"])
    r = producer.client.post(f"/api/projects/{project['id']}/stages",
                             json={"kind": "music", "name": "Score", "after_stage_id": first[1]["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["position"] == 2 and r.json()["gate"] is None
    got = stages(owner, project["id"])
    assert [s["name"] for s in got][:4] == ["Premise", "Script", "Score", "Breakdown"]
    order = [s["id"] for s in reversed(got)]
    r = producer.client.post(f"/api/projects/{project['id']}/stages/reorder", json={"stage_ids": order})
    assert r.status_code == 200
    assert [s["id"] for s in r.json()] == order
    r = producer.client.post(f"/api/projects/{project['id']}/stages/reorder", json={"stage_ids": order[:-1]})
    assert r.status_code == 422


def test_gated_stage_needs_approver_in_team(team):
    owner, producer, _, project = team
    r = producer.client.post(f"/api/projects/{project['id']}/stages",
                             json={"kind": "music", "name": "Music", "gate": "Sign-off"})
    assert r.status_code == 422 and r.json()["error"] == "approver_required"
    r = producer.client.post(f"/api/projects/{project['id']}/stages",
                             json={"kind": "music", "name": "Music", "gate": "Sign-off",
                                   "approver_user_id": str(uuid.uuid4())})
    assert r.status_code == 422 and r.json()["error"] == "not_a_member"


# --- 1.5 house templates -------------------------------------------------------------------------

def test_house_template_offered_and_isolated(team):
    owner, producer, director, project = team
    refs = stage(owner, project["id"], "references")
    assert producer.client.delete(f"/api/projects/{project['id']}/stages/{refs['id']}").status_code == 204
    r = producer.client.post("/api/project-templates", json={"project_id": project["id"], "name": "Brand ad"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    assert not r.json()["builtin"] and len(r.json()["stages"]) == 8
    # offered to another member of the workspace
    offered = director.client.get("/api/project-templates").json()
    assert [t["name"] for t in offered][-1] == "Brand ad"
    # a project from it copies the stages; editing the template later leaves the project unchanged
    p2 = director.client.post("/api/projects", json={"title": "From house", "template": tid}).json()
    before = [s["name"] for s in stages(director, p2["id"])]
    assert before == [n for n in SHORT_FILM if n != "References"]
    r = producer.client.patch(f"/api/project-templates/{tid}",
                              json={"stages": [{"kind": "premise", "name": "Pitch", "gate": "Gate A",
                                                "approver_role": "producer"}]})
    assert r.status_code == 200 and [s["name"] for s in r.json()["stages"]] == ["Pitch"]
    assert [s["name"] for s in stages(director, p2["id"])] == before
    # other workspaces never see it
    stranger = Person()
    stranger.signup()
    assert "Brand ad" not in [t["name"] for t in stranger.client.get("/api/project-templates").json()]
    assert producer.client.delete(f"/api/project-templates/{tid}").status_code == 204


def test_builtin_templates_read_only(team):
    owner, producer, director, project = team
    r = producer.client.patch("/api/project-templates/short-film", json={"name": "Mine"})
    assert r.status_code == 403
    assert producer.client.delete("/api/project-templates/ad").status_code == 403
    # directors cannot manage house templates
    r = director.client.post("/api/project-templates", json={"project_id": project["id"], "name": "D"})
    assert r.status_code == 403 and r.json()["permission"] == "templates.manage"


def test_bad_house_template_stage_422(team):
    owner, producer, _, project = team
    tid = producer.client.post("/api/project-templates", json={"project_id": project["id"], "name": "T"}).json()["id"]
    r = producer.client.patch(f"/api/project-templates/{tid}",
                              json={"stages": [{"kind": "premise", "name": "P", "gate": "Gate A"}]})
    assert r.status_code == 422 and "approver" in r.json()["detail"]
