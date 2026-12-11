# SPDX-License-Identifier: AGPL-3.0-or-later
"""1.2: `library.manage`, the item types, and route guards: a reviewer cannot edit, a client sees only
shared shots, and every new mutating project route is covered by the activity route walk."""
import uuid

from fastapi.routing import APIRoute

from peoplehelpers import new_member, uid
from studio.db import tenant_session
from studio.people.item_types import ITEM_TYPES
from studio.people.permissions import PERMISSIONS, Role, allows
from studio.preproduction.models import Shot


def test_library_manage_is_owner_and_producer_only():
    from studio.preproduction import registrations  # noqa: F401
    assert PERMISSIONS["library.manage"] == {Role.owner, Role.producer}
    assert not allows("director", "library.manage")


def test_item_types_registered():
    from studio.preproduction import registrations  # noqa: F401
    from studio.references import registrations as r  # noqa: F401
    assert {"shot", "library_asset", "reference", "music_track"} <= set(ITEM_TYPES)


def shots(person, pid, codes):
    out = []
    with tenant_session(person.company_id) as db:
        for i, code in enumerate(codes):
            s = Shot(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(pid), code=code, position=i)
            db.add(s)
            db.flush()
            out.append(str(s.id))
    return out


def test_client_sees_only_shared_shots(person):
    client = new_member(person, "client", "Cleo")
    project = person.project("Shared shots")
    pid = project["id"]
    assert person.client.post(f"/api/projects/{pid}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    a, b = shots(person, pid, ["1A", "1B"])
    assert [s["code"] for s in person.client.get(f"/api/projects/{pid}/shots").json()] == ["1A", "1B"]
    assert client.client.get(f"/api/projects/{pid}/shots").json() == []
    assert client.client.get(f"/api/shots/{a}").status_code == 404
    r = person.client.post(f"/api/projects/{pid}/shares",
                           json={"user_id": uid(client), "items": [{"item_type": "shot", "item_id": b}]})
    assert r.status_code in (200, 201), r.text
    assert [s["id"] for s in client.client.get(f"/api/projects/{pid}/shots").json()] == [b]
    assert client.client.get(f"/api/shots/{b}").status_code == 200
    assert client.client.get(f"/api/shots/{a}").status_code == 404


def test_reviewer_reads_but_cannot_edit(person):
    reviewer = new_member(person, "reviewer", "Rae")
    project = person.project()
    pid = project["id"]
    assert reviewer.client.get(f"/api/projects/{pid}/shots").status_code == 200
    r = reviewer.client.put(f"/api/projects/{pid}/beat-grid", json={"track_id": None, "offset_s": 0})
    assert r.status_code == 403 and r.json()["permission"] == "content.edit"


def test_new_mutating_routes_are_guarded_and_logged():
    from studio.main import app
    from studio.preproduction.routes import routers
    ours = {(m, r.path) for router in routers() for r in router.routes if isinstance(r, APIRoute)
            for m in r.methods if m in ("POST", "PUT", "PATCH", "DELETE")}
    assert ours
    for r in app.routes:
        if not isinstance(r, APIRoute):
            continue
        for m in r.methods:
            if (m, r.path.removeprefix("/api")) in ours:
                perms = {getattr(d.call, "permission", None) for d in r.dependant.dependencies}
                assert perms & {"content.edit", "content.approve", "library.manage"}, r.path
                if "{project_id}" in r.path:
                    assert getattr(r.endpoint, "__activity__", "").startswith(("logged", "not logged")), r.path
