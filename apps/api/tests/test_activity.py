# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 2: the append-only activity log, reading it, and route coverage."""
import datetime as dt

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from peoplehelpers import new_member, uid
from projecthelpers import activity_rows, stage
from studio.db import tenant_session
from studio.projects import activity


# --- 2.1 append-only -----------------------------------------------------------------------------

def test_record_and_app_role_cannot_update_or_delete(person):
    p = person.project("Log")
    with tenant_session(person.company_id) as db:
        activity.record(db, None, p["id"], "noted", "project", p["id"], "The system noted something")
    rows = activity_rows(p["id"])
    assert rows[-1]["via"] == "system" and rows[-1]["actor_id"] is None
    assert rows[0]["via"] == "app" and str(rows[0]["actor_id"]) == uid(person)
    for sql in ("update activity set summary = 'x' where project_id = :p",
                "delete from activity where project_id = :p"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with tenant_session(person.company_id) as db:
                db.execute(text(sql), {"p": p["id"]})
    assert len(activity_rows(p["id"])) == len(rows)


def test_via_from_principal():
    class P:
        user_id = "u1"
        via = "token"
    assert activity.actor_and_via(P()) == ("u1", "token")
    P.via = "session"
    assert activity.actor_and_via(P()) == ("u1", "app")
    assert activity.actor_and_via(None) == (None, "system")


# --- 2.2 reading ---------------------------------------------------------------------------------

@pytest.fixture
def busy(person):
    """A project where the owner and Ana (producer) each changed things."""
    ana = new_member(person, "producer", "Ana")
    p = person.project("Busy")
    premise = stage(person, p["id"], "premise")
    refs = stage(person, p["id"], "references")
    ana.client.patch(f"/api/projects/{p['id']}/stages/{premise['id']}", json={"name": "Concept"})
    ana.client.delete(f"/api/projects/{p['id']}/stages/{refs['id']}")
    person.client.patch(f"/api/projects/{p['id']}", json={"title": "Busy film"})
    return person, ana, p, premise, refs


def test_newest_first_and_filter_by_person(busy):
    owner, ana, p, _, _ = busy
    r = owner.client.get(f"/api/projects/{p['id']}/activity")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["verb"] for i in items] == ["renamed", "removed", "renamed", "created"]
    assert items[0]["actor_name"] == owner.name and items[0]["item_url"] == f"/p/{p['id']}"
    r = owner.client.get(f"/api/projects/{p['id']}/activity", params={"actor_id": uid(ana)})
    got = r.json()["items"]
    assert len(got) == 2 and all(i["actor_name"] == "Ana" for i in got)


def test_item_history_and_removed_item(busy):
    owner, _, p, premise, refs = busy
    r = owner.client.get(f"/api/projects/{p['id']}/activity",
                         params={"item_type": "stage", "item_id": premise["id"]})
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["summary"] == "Ana renamed Premise to Concept"
    assert items[0]["item_title"] == "Concept" and not items[0]["item_removed"]
    r = owner.client.get(f"/api/projects/{p['id']}/activity", params={"item_id": refs["id"]})
    removed = r.json()["items"][0]
    assert removed["verb"] == "removed" and removed["item_removed"] and removed["item_title"] == "References"


def test_date_range_and_paging(busy):
    owner, _, p, _, _ = busy
    base = f"/api/projects/{p['id']}/activity"
    page1 = owner.client.get(base, params={"limit": 3}).json()
    assert len(page1["items"]) == 3 and page1["next_cursor"]
    page2 = owner.client.get(base, params={"limit": 3, "cursor": page1["next_cursor"]}).json()
    assert [i["verb"] for i in page2["items"]] == ["created"] and page2["next_cursor"] is None
    future = (dt.datetime.now(dt.UTC) + dt.timedelta(days=1)).isoformat()
    assert owner.client.get(base, params={"since": future}).json()["items"] == []
    assert len(owner.client.get(base, params={"until": future}).json()["items"]) == 4
    assert owner.client.get(base, params={"cursor": "nonsense"}).status_code == 422


def test_deleted_task_shows_removed(person):
    from studio.db import owner_engine
    with owner_engine().connect() as c:
        if not c.execute(text("select to_regclass('tasks') is not null")).scalar_one():
            pytest.skip("tasks table not migrated yet (projects-and-board group 4)")
    p = person.project("Tasks")
    s = stage(person, p["id"], "premise")
    t = person.client.post(f"/api/projects/{p['id']}/tasks", json={"title": "Logline", "stage_id": s["id"]}).json()
    assert person.client.delete(f"/api/tasks/{t['id']}").status_code == 204
    items = person.client.get(f"/api/projects/{p['id']}/activity", params={"item_id": t["id"]}).json()["items"]
    assert items and all(i["item_removed"] for i in items)


def test_client_refused(busy):
    owner, _, p, _, _ = busy
    client = new_member(owner, "client", "Cleo")
    from studio.db import owner_engine
    with owner_engine().begin() as c:  # give the client a role on the project so it is visible
        c.execute(text("insert into project_members (company_id, project_id, user_id, role) "
                       "values (:c, :p, :u, 'client')"), {"c": owner.company_id, "p": p["id"], "u": uid(client)})
    r = client.client.get(f"/api/projects/{p['id']}/activity")
    assert r.status_code == 403 and r.json()["permission"] == "activity.view"


# --- 2.3 coverage --------------------------------------------------------------------------------

# Mutating routes under /projects/{project_id} owned by other changes that have not marked themselves
# yet. Each owner should add @activity.logged (and record()) or @activity.not_logged("why") and delete
# its line here; the test fails once a listed route is marked, so the list only shrinks.
PENDING: dict = {}
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def api_routes(routes, prefix=""):
    """Every APIRoute with its full path; FastAPI keeps included routers wrapped, not flattened."""
    for r in routes:
        if hasattr(r, "original_router"):
            ctx = getattr(r, "include_context", None)
            yield from api_routes(r.original_router.routes,
                                  prefix + (getattr(ctx, "prefix", "") or "") + r.original_router.prefix)
        elif isinstance(r, APIRoute):
            yield prefix + r.path, r


def project_routes():
    from studio.main import app
    for path, r in api_routes(app.routes):
        if path.startswith("/api/projects/{project_id}"):
            for m in r.methods & MUTATING:
                yield m, path, getattr(r.endpoint, "__activity__", None)


def test_route_walk_finds_project_routes():
    """Guards the coverage test against walking nothing (it would then pass vacuously)."""
    assert ("POST", "/api/projects/{project_id}/stages/{stage_id}/pass", "logged") in set(project_routes())


def test_every_mutating_project_route_is_marked():
    unmarked = sorted(f"{m} {path}" for m, path, mark in project_routes()
                      if mark is None and (m, path) not in PENDING)
    assert not unmarked, ("Mark these routes @activity.logged (and call activity.record) or "
                          "@activity.not_logged('why'):\n" + "\n".join(unmarked))
    stale = sorted(f"{m} {p}" for m, p, mark in project_routes() if mark and (m, p) in PENDING)
    assert not stale, "Remove these from PENDING, they are marked now:\n" + "\n".join(stale)


@pytest.fixture
def no_premise_requirements():
    from studio.projects import registry
    with registry.isolated("premise"):
        yield


def test_this_changes_logged_routes_write_activity(person, no_premise_requirements):
    """Every route of this change marked `logged` writes a row when called (probe per route)."""
    p = person.project("Probe")
    pid = p["id"]
    stages_ = person.client.get(f"/api/projects/{pid}/stages").json()
    premise, script, refs = stages_[0], stages_[1], stages_[4]
    base = f"/api/projects/{pid}"
    probes = {
        ("PATCH", "/api/projects/{project_id}"): lambda: person.client.patch(base, json={"title": "Probe 2"}),
        ("POST", "/api/projects/{project_id}/stages"):
            lambda: person.client.post(f"{base}/stages", json={"kind": "music", "name": "Music"}),
        ("PATCH", "/api/projects/{project_id}/stages/{stage_id}"):
            lambda: person.client.patch(f"{base}/stages/{script['id']}", json={"name": "Screenplay"}),
        ("POST", "/api/projects/{project_id}/stages/reorder"):
            lambda: person.client.post(f"{base}/stages/reorder", json={
                "stage_ids": [s["id"] for s in reversed(person.client.get(f"{base}/stages").json())]}),
        ("DELETE", "/api/projects/{project_id}/stages/{stage_id}"):
            lambda: person.client.delete(f"{base}/stages/{refs['id']}"),
        ("PUT", "/api/projects/{project_id}/stages/{stage_id}/checks/{idx}"):
            lambda: person.client.put(f"{base}/stages/{premise['id']}/checks/0", json={"checked": True}),
        ("POST", "/api/projects/{project_id}/stages/{stage_id}/pass"):
            lambda: person.client.post(f"{base}/stages/{premise['id']}/pass",
                                       json={"anyway": True, "reason": "probe"}),
        ("POST", "/api/projects/{project_id}/stages/{stage_id}/reopen"):
            lambda: person.client.post(f"{base}/stages/{premise['id']}/reopen", json={"reason": "probe"}),
    }
    ours = {(m, path) for m, path, mark in project_routes() if mark == "logged"
            and (path == "/api/projects/{project_id}" or "/stages" in path)}
    assert ours == set(probes), sorted(ours ^ set(probes))
    if not premise["checklist"]:
        probes.pop(("PUT", "/api/projects/{project_id}/stages/{stage_id}/checks/{idx}"))
    order = [("PATCH", "/api/projects/{project_id}"), ("POST", "/api/projects/{project_id}/stages"),
             ("PATCH", "/api/projects/{project_id}/stages/{stage_id}"),
             ("POST", "/api/projects/{project_id}/stages/reorder"),
             ("PUT", "/api/projects/{project_id}/stages/{stage_id}/checks/{idx}"),
             ("POST", "/api/projects/{project_id}/stages/{stage_id}/pass"),
             ("POST", "/api/projects/{project_id}/stages/{stage_id}/reopen"),
             ("DELETE", "/api/projects/{project_id}/stages/{stage_id}")]
    for key in order:
        if key not in probes:
            continue
        before = len(activity_rows(pid))
        r = probes[key]()
        assert r.status_code < 300, (key, r.status_code, r.text)
        assert len(activity_rows(pid)) == before + 1, key


def test_upload_writes_activity(person):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40
    project = person.project("Uploads")
    r = person.client.post(f"/api/projects/{project['id']}/assets", files={"file": ("still.png", png, "image/png")})
    assert r.status_code == 201, r.text
    rows = [a for a in activity_rows(project["id"]) if a["item_type"] == "asset"]
    assert len(rows) == 1 and rows[0]["verb"] == "uploaded" and "still.png" in rows[0]["summary"]
