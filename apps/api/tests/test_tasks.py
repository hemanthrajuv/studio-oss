# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 4: tasks (4.1), notifications and task email (4.2), My tasks (4.3)."""
import datetime as dt

import pytest
from sqlalchemy import text

from conftest import Person
from peoplehelpers import new_member, uid
from projecthelpers import activity_rows, stage
from studio.db import owner_engine
from studio.projects import registry

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40


def upload(person, project_id, name="frame.png"):
    r = person.client.post(f"/api/projects/{project_id}/assets", files={"file": (name, PNG, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_task(who, project, kind="preproduction", **body):
    s = stage(who, project["id"], kind)
    r = who.client.post(f"/api/projects/{project['id']}/tasks", json={"title": "A task", "stage_id": s["id"], **body})
    return r


def task(who, project, kind="preproduction", **body) -> dict:
    r = add_task(who, project, kind, **body)
    assert r.status_code == 201, r.text
    return r.json()


def patch(who, t, **body):
    return who.client.patch(f"/api/tasks/{t['id']}", json=body)


def mail_jobs(to_user_id: str) -> list[dict]:
    with owner_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(text(
            "select j.* from jobs j join users u on u.email = j.input->>'to' "
            "where j.kind = 'mail.send' and u.id = :u"), {"u": to_user_id})]


def bell(who) -> dict:
    r = who.client.get("/api/notifications")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def team(person):
    producer = new_member(person, "producer", "Paula")
    ana = new_member(person, "artist", "Ana")
    reviewer = new_member(person, "reviewer", "Rex")
    client = new_member(person, "client", "Cleo")
    project = person.project("Night Swim")
    return person, producer, ana, reviewer, client, project


# --- 4.1 tasks ---------------------------------------------------------------------------------

def test_create_task_with_link_and_due_date(team):
    owner, producer, ana, *_, project = team
    asset = upload(owner, project["id"])
    t = task(producer, project, title="Lock Mira's face", due_on="2026-12-14", link_type="asset", link_id=asset)
    assert t["status"] == "todo" and t["due_on"] == "2026-12-14" and t["link_id"] == asset
    assert t["stage_id"] == stage(owner, project["id"], "preproduction")["id"]
    board = producer.client.get(f"/api/projects/{project['id']}/tasks").json()
    assert [b["id"] for b in board] == [t["id"]]
    assert any(a["verb"] == "created" and a["item_type"] == "task" for a in activity_rows(project["id"]))


def test_cross_project_link_is_422(team):
    owner, producer, *_, project = team
    elsewhere = owner.project("Other film")
    asset = upload(owner, elsewhere["id"])
    r = add_task(producer, project, link_type="asset", link_id=asset)
    assert r.status_code == 422 and r.json()["error"] == "bad_link"
    assert add_task(producer, project, link_type="nothing", link_id=asset).status_code == 422


def test_assign_to_artist_and_outsider(team):
    owner, producer, ana, _, client, project = team
    t = task(producer, project)
    r = patch(producer, t, assignee_id=uid(ana))
    assert r.status_code == 200 and r.json()["assignee_name"] == "Ana"
    assert any(a["verb"] == "assigned" for a in activity_rows(project["id"]))
    r = patch(producer, t, assignee_id=uid(client))  # a client with no role on the project
    assert r.status_code == 422 and r.json()["error"] == "bad_assignee"
    stranger = Person(name="Stranger")
    stranger.signup()
    assert patch(producer, t, assignee_id=uid(stranger)).status_code == 422


def test_artist_cannot_assign_others_but_can_take_a_task(team):
    owner, producer, ana, *_, project = team
    t = task(producer, project)
    r = patch(ana, t, assignee_id=uid(producer))
    assert r.status_code == 403 and r.json()["permission"] == "tasks.assign"
    assert patch(ana, t, assignee_id=uid(ana)).json()["assignee_id"] == uid(ana)


def test_blocked_task_cannot_start(team):
    owner, producer, ana, *_, project = team
    t = task(producer, project, kind="script")  # Gate A (Premise) has not passed
    assert t["blocked"] and t["blocked_by"] == "Gate A"
    r = patch(producer, t, status="doing")
    assert r.status_code == 409 and r.json()["error"] == "gate_closed" and r.json()["gate"] == "Gate A"
    assert patch(producer, t, title="Still allowed").status_code == 200
    premise = task(producer, project, kind="premise")  # a stage's own gate never blocks it
    assert not premise["blocked"] and patch(producer, premise, status="doing").status_code == 200


def test_assignee_may_change_own_status(team):
    owner, producer, ana, reviewer, _, project = team
    t = task(producer, project, kind="premise", assignee_id=uid(reviewer))
    r = patch(reviewer, t, status="review")  # reviewers lack tasks.edit
    assert r.status_code == 200 and r.json()["status"] == "review"
    assert patch(reviewer, t, title="Renamed").status_code == 403
    other = task(producer, project, kind="premise")
    assert patch(reviewer, other, status="doing").status_code == 403


def test_move_orders_and_changes_column(team):
    owner, producer, *_, project = team
    a, b, c = (task(producer, project, kind="premise", title=n) for n in "abc")
    script = stage(owner, project["id"], "script")
    r = producer.client.post(f"/api/tasks/{c['id']}/move", json={"stage_id": a["stage_id"], "before_id": a["id"]})
    assert r.status_code == 200
    board = producer.client.get(f"/api/projects/{project['id']}/tasks").json()
    assert [t["title"] for t in board] == ["a", "c", "b"]
    r = producer.client.post(f"/api/tasks/{b['id']}/move", json={"stage_id": script["id"]})
    assert r.json()["stage_id"] == script["id"] and r.json()["blocked_by"] == "Gate A"
    assert any(x["verb"] == "moved" for x in activity_rows(project["id"]))


def test_soft_delete(team):
    owner, producer, *_, project = team
    t = task(producer, project)
    assert producer.client.delete(f"/api/tasks/{t['id']}").status_code == 204
    assert producer.client.get(f"/api/projects/{project['id']}/tasks").json() == []
    assert patch(producer, t, title="x").status_code == 404
    with owner_engine().connect() as c:
        assert c.execute(text("select deleted_at is not null from tasks where id = :t"), {"t": t["id"]}).scalar()


def test_other_workspace_cannot_see_task(team, other):
    owner, producer, *_, project = team
    t = task(producer, project)
    assert patch(other, t, title="mine").status_code == 404
    assert other.client.get(f"/api/projects/{project['id']}/tasks").status_code == 404


# --- 4.2 notifications and email -------------------------------------------------------------------

def test_assign_notifies_and_emails(team):
    owner, producer, ana, *_, project = team
    t = task(producer, project, title="Lock Mira's face", due_on="2026-12-14")
    patch(producer, t, assignee_id=uid(ana))
    b = bell(ana)
    assert b["unread"] == 1
    n = b["items"][0]
    assert n["kind"] == "task_assigned" and "Paula" in n["text"] and "Night Swim" in n["text"]
    assert "14 Dec" in n["text"] and n["link"] == f"/p/{project['id']}/board"
    jobs = mail_jobs(uid(ana))
    assert len(jobs) == 1 and "Lock Mira's face" in jobs[0]["input"]["subject"]


def test_self_assign_sends_nothing(team):
    owner, producer, ana, *_, project = team
    t = task(ana, project)
    patch(ana, t, assignee_id=uid(ana))
    assert bell(ana)["unread"] == 0 and mail_jobs(uid(ana)) == []


def test_task_emails_off_still_notifies_in_app(team):
    owner, producer, ana, *_, project = team
    r = ana.client.patch("/api/me/settings", json={"task_emails": False})
    assert r.status_code == 200 and r.json()["task_emails"] is False
    t = task(producer, project, assignee_id=uid(ana))
    assert bell(ana)["unread"] == 1 and mail_jobs(uid(ana)) == []
    assert t["assignee_id"] == uid(ana)


def test_done_notifies_the_assigner(team):
    owner, producer, ana, *_, project = team
    t = task(producer, project, kind="premise", assignee_id=uid(ana))
    r = patch(ana, t, status="done")
    assert r.status_code == 200 and r.json()["done_at"]
    b = bell(producer)
    assert b["unread"] == 1 and b["items"][0]["kind"] == "task_done" and "Ana" in b["items"][0]["text"]
    assert patch(ana, t, status="todo").json()["done_at"] is None


def test_mark_read_lowers_the_count(team):
    owner, producer, ana, *_, project = team
    for i in range(2):
        task(producer, project, title=f"t{i}", assignee_id=uid(ana))
    b = bell(ana)
    assert b["unread"] == 2
    r = ana.client.post(f"/api/notifications/{b['items'][0]['id']}/read")
    assert r.status_code == 200 and r.json()["read_at"]
    assert bell(ana)["unread"] == 1
    assert producer.client.post(f"/api/notifications/{b['items'][1]['id']}/read").status_code == 404
    assert ana.client.post("/api/notifications/read-all").status_code == 204
    assert bell(ana)["unread"] == 0


def test_settings_read_speed_bounds(person):
    assert person.client.patch("/api/me/settings", json={"read_speed": 3}).status_code == 422
    r = person.client.patch("/api/me/settings", json={"read_speed": 1.5})
    assert r.status_code == 200 and r.json() == {"task_emails": True, "read_speed": 1.5}


# --- 4.3 My tasks ----------------------------------------------------------------------------------

def test_my_tasks_across_three_projects(team):
    owner, producer, ana, *_, project = team
    p2, p3 = producer.project("Second"), producer.project("Third")
    late = task(producer, p2, kind="premise", title="late", due_on="2026-12-20", assignee_id=uid(ana))
    soon = task(producer, p3, kind="premise", title="soon", due_on="2026-12-11", assignee_id=uid(ana))
    undated = task(producer, project, kind="premise", title="undated", assignee_id=uid(ana))
    done = task(producer, project, kind="premise", title="done", assignee_id=uid(ana))
    patch(ana, done, status="done")
    task(producer, project, kind="premise", title="not mine")
    r = ana.client.get("/api/me/tasks")
    assert r.status_code == 200, r.text
    got = r.json()["tasks"]
    assert [t["id"] for t in got] == [soon["id"], late["id"], undated["id"]]
    assert [t["project_title"] for t in got] == ["Third", "Second", "Night Swim"]


def test_my_tasks_solo_unassigned(person):
    project = person.project("Solo film")
    b = task(person, project, kind="premise", title="b", due_on="2026-12-30")
    a = task(person, project, kind="premise", title="a", due_on="2026-12-12")
    c = task(person, project, kind="premise", title="c")
    got = person.client.get("/api/me/tasks").json()
    assert [t["id"] for t in got["tasks"]] == [a["id"], b["id"], c["id"]]


def test_my_tasks_lists_gates_i_can_pass(team):
    owner, producer, ana, *_, project = team
    with registry.isolated():
        registry.replace_requirements("premise", [lambda db, p: []])
        gates = owner.client.get("/api/me/tasks").json()["gates"]
        assert [(g["project_title"], g["gate"]) for g in gates] == [("Night Swim", "Gate A")]
        assert ana.client.get("/api/me/tasks").json()["gates"] == []  # artists can't pass gates
        registry.replace_requirements("premise", [lambda db, p: ["The premise needs an approved version."]])
        assert owner.client.get("/api/me/tasks").json()["gates"] == []
