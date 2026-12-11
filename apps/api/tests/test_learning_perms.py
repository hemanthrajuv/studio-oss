# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 1.2: permissions registered per role, and enforced on /traces and /prompts."""
from peoplehelpers import new_member
from studio.learning import perms
from studio.people.permissions import PERMISSIONS, Role

# design.md "Endpoints and permissions", column order O P D A E R C
TABLE = """
traces.view      1111110
learning.view    1111110
prompts.edit     1110000
prompts.promote  1010000
evals.manage     1010000
evals.run        1110000
"""


def test_learning_permissions_per_role():
    for line in TABLE.strip().splitlines():
        name, bits = line.split()
        assert PERMISSIONS[name] == frozenset(r for r, b in zip(Role, bits) if b == "1"), name
    assert perms.TRACES_VIEW == "traces.view" and perms.EVALS_RUN == "evals.run"


def test_client_gets_403_on_traces_and_prompts(person):
    client = new_member(person, "client", "Client")
    for path, permission in (("/api/traces", "traces.view"), ("/api/prompts", "learning.view")):
        r = client.client.get(path)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["permission"] == permission
    artist = new_member(person, "artist", "Artist")
    assert artist.client.get("/api/traces").status_code == 200
    r = artist.client.get("/api/prompts")
    assert r.status_code == 200 and any(p["key"] == "keyframe.still" for p in r.json())


# ---- /traces is scoped to the projects the caller can see (security review) --------------------------

def _trace(company_id, project_id, title):
    from sqlalchemy import text
    from studio.db import owner_engine
    with owner_engine().begin() as c:
        return str(c.execute(text("insert into traces (company_id, project_id, kind, title) "
                                  "values (:c, :p, 'demo', :t) returning id"),
                             {"c": company_id, "p": project_id, "t": title}).scalar())


def _titles(person, query=""):
    r = person.client.get("/api/traces" + query)
    return r.status_code, sorted(t["title"] for t in r.json()["traces"]) if r.status_code == 200 else r.json()


def test_traces_are_scoped_to_visible_projects(person):
    from peoplehelpers import uid
    a, b = person.project("Film A"), person.project("Film B")
    _trace(person.company_id, a["id"], "a")
    _trace(person.company_id, b["id"], "b")
    _trace(person.company_id, None, "workspace")

    # a member the workspace limits to their own projects, with a director role on A only
    limited = new_member(person, "client", "Limited")
    assert person.client.post(f"/api/projects/{a['id']}/members",
                              json={"user_id": uid(limited), "role": "director"}).status_code == 201
    assert _titles(limited) == (200, ["a"])
    assert _titles(limited, f"?project={a['id']}") == (200, ["a"])
    assert limited.client.get(f"/api/traces?project={b['id']}").status_code == 404

    # a guest (client on A) sees no traces at all, and B does not exist for them
    guest = new_member(person, "client", "Guest")
    assert person.client.post(f"/api/projects/{a['id']}/members",
                              json={"user_id": uid(guest), "role": "client"}).status_code == 201
    assert guest.client.get("/api/traces").status_code == 403
    assert guest.client.get(f"/api/traces?project={b['id']}").status_code == 404
    assert guest.client.get(f"/api/traces?project={a['id']}").status_code == 403

    # a team member sees every project's traces and the workspace ones
    assert _titles(new_member(person, "artist", "Artist")) == (200, ["a", "b", "workspace"])
