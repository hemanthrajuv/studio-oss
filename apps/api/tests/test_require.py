# SPDX-License-Identifier: AGPL-3.0-or-later
"""The real require(): every permission × every role, workspace and project scope, against probe routes."""
import uuid

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text

import studio.main  # noqa: F401  # imports every module, so every registered permission is in the table
from conftest import Person
from studio.deps import require
from studio.people.permissions import PERMISSIONS, Role

ALL = sorted(PERMISSIONS)


def probe_app():
    app = studio.main.create_app()

    def ok():
        return {"ok": True}

    for name in ALL:
        app.add_api_route(f"/api/_probe/ws/{name}", ok, methods=["GET"], dependencies=[Depends(require(name))])
        app.add_api_route(f"/api/_probe/projects/{{project_id}}/{name}", ok, methods=["GET"],
                          dependencies=[Depends(require(name))])
    return app


@pytest.fixture(scope="module")
def probe(database):
    p = Person()
    assert p.signup().status_code == 201
    project = p.project("Probe")
    client = TestClient(probe_app())
    client.cookies = p.client.cookies
    return p, client, project["id"]


def set_roles(engine, person: Person, workspace: str, project_id: str | None = None, project_role: str | None = None):
    with engine.begin() as c:
        c.execute(text("update memberships set role = :r where user_id = :u and org_id = :o"),
                  {"r": workspace, "u": person.me["user"]["id"], "o": person.org_id})
        c.execute(text("delete from project_members where user_id = :u"), {"u": person.me["user"]["id"]})
        if project_role:
            c.execute(text("insert into project_members (company_id, project_id, user_id, role) "
                           "values (:c, :p, :u, :r)"),
                      {"c": person.company_id, "p": project_id, "u": person.me["user"]["id"], "r": project_role})


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("permission", ALL)
def test_workspace_role(database, probe, permission, role):
    person, client, _ = probe
    set_roles(database, person, role)
    r = client.get(f"/api/_probe/ws/{permission}")
    if role in PERMISSIONS[permission]:
        assert r.status_code == 200, r.text
    else:
        assert r.status_code == 403, r.text
        assert r.json()["permission"] == permission and r.json()["error"] == "forbidden"


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("permission", ALL)
def test_project_role_overrides_workspace_role(database, probe, permission, role):
    person, client, project_id = probe
    # the workspace role is the opposite answer where possible, so only the project role can decide
    workspace = Role.client if role in PERMISSIONS[permission] else Role.owner
    set_roles(database, person, workspace, project_id, role)
    r = client.get(f"/api/_probe/projects/{project_id}/{permission}")
    assert r.status_code == (200 if role in PERMISSIONS[permission] else 403), r.text


def test_client_without_project_role_gets_404(database, probe):
    person, client, project_id = probe
    set_roles(database, person, Role.client)
    assert client.get(f"/api/_probe/projects/{project_id}/projects.view").status_code == 404
    assert client.get(f"/api/projects/{project_id}").status_code == 404
    set_roles(database, person, Role.reviewer)  # a non-client with no project row uses the workspace role
    assert client.get(f"/api/_probe/projects/{project_id}/projects.view").status_code == 200
    assert client.get(f"/api/_probe/projects/{project_id}/content.edit").status_code == 403


def test_unknown_project_is_404(probe):
    _, client, _ = probe
    assert client.get(f"/api/_probe/projects/{uuid.uuid4()}/projects.view").status_code == 404
    assert client.get("/api/_probe/projects/not-a-uuid/projects.view").status_code == 404


def test_role_change_applies_on_next_request(database, probe):
    person, client, project_id = probe
    set_roles(database, person, Role.producer)
    assert client.patch(f"/api/projects/{project_id}", json={"title": "Edited"},
                        headers={"X-CSRF-Token": person.me["csrf_token"]}).status_code == 200
    set_roles(database, person, Role.reviewer)
    r = client.patch(f"/api/projects/{project_id}", json={"title": "Again"},
                     headers={"X-CSRF-Token": person.me["csrf_token"]})
    assert r.status_code == 403 and r.json()["permission"] == "projects.edit"
    set_roles(database, person, Role.owner)


def api_routes(routes):
    for r in routes:
        if hasattr(r, "original_router"):  # FastAPI wraps included routers
            yield from api_routes(r.original_router.routes)
        else:
            yield r


def test_every_route_permission_is_registered():
    names = set()
    for route in api_routes(studio.main.app.routes):
        for dep in getattr(getattr(route, "dependant", None), "dependencies", []) or []:
            stack = [dep]
            while stack:
                d = stack.pop()
                perm = getattr(d.call, "permission", None)
                if perm:
                    names.add(perm)
                stack.extend(d.dependencies)
    assert names, "no require() found on any route"
    assert names <= PERMISSIONS.keys()
