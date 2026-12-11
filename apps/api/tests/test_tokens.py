# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp groups 1.2 and 2: permissions, API tokens (create, list, revoke), bearer authentication,
scopes with default deny, project binding, and the whoami connection test."""
import datetime as dt
import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from peoplehelpers import new_member, uid
from studio.db import owner_engine
from studio.copilot import perms as _copilot_perms  # noqa: F401
from studio.people.permissions import PERMISSIONS, Role
from studio.tokens import perms as _token_perms  # noqa: F401
from studio.tokens import scopes
from tokenhelpers import bearer, issue, set_role

# design.md "Endpoints (under /api) and permissions", column order O P D A E R C
TABLE = """
copilot.use           1111110
tokens.manage         1111110
tokens.admin          1000000
agent.calls.view_all  1000000
"""


# --- 1.2 ------------------------------------------------------------------------------------------

def test_permissions_per_role():
    for line in TABLE.strip().splitlines():
        name, bits = line.split()
        assert PERMISSIONS[name] == frozenset(r for r, b in zip(Role, bits) if b == "1"), name


def test_client_gets_403_on_the_copilot(person):
    client = new_member(person, "client", "Cleo Client")
    r = client.client.post("/api/copilot/threads", json={})
    assert r.status_code == 403 and r.json()["permission"] == "copilot.use", r.text
    assert client.client.post("/api/tokens", json={"name": "x", "scopes": ["read"]}).status_code == 403
    assert person.client.post("/api/copilot/threads", json={}).status_code == 201


# --- 2.1 ------------------------------------------------------------------------------------------

def test_value_is_shown_once_and_only_its_hash_is_stored(person):
    made = issue(person)
    value = made["value"]
    assert value.startswith("stu_") and len(value) == 47 and made["token"]["prefix"] == value[:8]
    assert value in made["snippets"]["claude_code"] and "/api/mcp" in made["snippets"]["claude_code"]
    assert "claude mcp add --transport http studio " in made["snippets"]["claude_code"]
    assert value in made["snippets"]["claude_desktop"]
    listed = person.client.get("/api/tokens")
    assert listed.status_code == 200 and value not in listed.text and value[8:] not in listed.text
    assert [t["name"] for t in listed.json()] == ["Claude laptop"]
    with owner_engine().connect() as c:
        stored = c.execute(text("select token_hash from api_tokens where id = :i"), {"i": made["token"]["id"]}).scalar()
    assert bytes(stored) == hashlib.sha256(value.encode()).digest()
    assert issue(person)["value"] != value


def test_revoked_token_answers_401_on_its_next_call(person):
    made = issue(person)
    c = bearer(made["value"])
    assert c.get("/api/tokens/whoami").status_code == 200
    r = person.client.post(f"/api/tokens/{made['token']['id']}/revoke")
    assert r.status_code == 200 and r.json()["state"] == "revoked"
    assert c.get("/api/tokens/whoami").status_code == 401
    assert c.get("/api/projects").status_code == 401


def test_expired_token_answers_401(person):
    made = issue(person, expires_at=(dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)).isoformat())
    with owner_engine().begin() as c:
        c.execute(text("update api_tokens set expires_at = now() - interval '1 second' where id = :i"),
                  {"i": made["token"]["id"]})
    assert bearer(made["value"]).get("/api/projects").status_code == 401
    assert person.client.get("/api/tokens").json()[0]["state"] == "expired"


def test_owner_revokes_another_members_token_others_cannot(person):
    director = new_member(person, "director", "Dee")
    producer = new_member(person, "producer", "Pat")
    made = issue(director)
    assert producer.client.post(f"/api/tokens/{made['token']['id']}/revoke").status_code == 404
    assert [t["name"] for t in director.client.get("/api/tokens").json()] == ["Claude laptop"]
    assert producer.client.get("/api/tokens", params={"all": True}).status_code == 403
    every = person.client.get("/api/tokens", params={"all": True})
    assert every.status_code == 200 and made["token"]["id"] in [t["id"] for t in every.json()]
    assert person.client.post(f"/api/tokens/{made['token']['id']}/revoke").status_code == 200
    assert bearer(made["value"]).get("/api/projects").status_code == 401


def test_removed_members_tokens_stop(person):
    artist = new_member(person, "artist", "Ari")
    made = issue(artist)
    assert bearer(made["value"]).get("/api/projects").status_code == 200
    assert person.client.delete(f"/api/members/{uid(artist)}").status_code == 204
    assert bearer(made["value"]).get("/api/projects").status_code == 401
    with owner_engine().connect() as c:
        assert c.execute(text("select revoked_at is not null from api_tokens where id = :i"),
                         {"i": made["token"]["id"]}).scalar() is True


def test_bad_input_is_refused(person):
    assert person.client.post("/api/tokens", json={"name": "x", "scopes": ["admin"]}).status_code == 422
    assert person.client.post("/api/tokens", json={"name": "x", "scopes": []}).status_code == 422
    past = (dt.datetime.now(dt.UTC) - dt.timedelta(days=1)).isoformat()
    assert person.client.post("/api/tokens", json={"name": "x", "scopes": ["read"], "expires_at": past}).status_code == 422


def test_token_cannot_manage_tokens(person):
    made = issue(person, scopes=("read", "write", "generate", "review"))
    c = bearer(made["value"])
    r = c.post("/api/tokens", json={"name": "child", "scopes": ["read"]})
    assert r.status_code == 403 and r.json()["error"] == "token_denied", r.text
    assert c.post(f"/api/tokens/{made['token']['id']}/revoke").status_code == 403


# --- 2.2 ------------------------------------------------------------------------------------------

def test_bearer_request_needs_no_csrf_token(person):
    c = bearer(issue(person)["value"])
    r = c.post("/api/projects", json={"title": "Made with a token"})
    assert r.status_code == 201, r.text
    acts = person.client.get(f"/api/projects/{r.json()['id']}/activity").json()
    assert any(e["via"] == "token" for e in acts["items"]), acts


def test_cookie_and_bearer_together_is_400(person):
    value = issue(person)["value"]
    person.client.headers["Authorization"] = f"Bearer {value}"
    try:
        r = person.client.get("/api/projects")
        assert r.status_code == 400, r.text
        assert person.client.get("/api/tokens/whoami").status_code == 400
    finally:
        del person.client.headers["Authorization"]


def test_token_in_the_query_string_is_ignored(person):
    from studio.main import app
    value = issue(person)["value"]
    anon = TestClient(app)
    for param in ("token", "access_token", "api_key"):
        assert anon.get("/api/projects", params={param: value}).status_code == 401
    anon.cookies.set("studio_session", value)
    assert anon.get("/api/projects").status_code == 401


def test_last_used_at_is_written_at_most_once_a_minute(person):
    made = issue(person)
    c = bearer(made["value"])

    def last():
        with owner_engine().connect() as conn:
            return conn.execute(text("select last_used_at from api_tokens where id = :i"),
                                {"i": made["token"]["id"]}).scalar()
    assert last() is None
    c.get("/api/projects")
    first = last()
    assert first is not None
    c.get("/api/projects")
    assert last() == first
    with owner_engine().begin() as conn:
        conn.execute(text("update api_tokens set last_used_at = now() - interval '2 minutes' where id = :i"),
                     {"i": made["token"]["id"]})
    stale = last()
    c.get("/api/projects")
    assert last() > stale


def test_unknown_or_malformed_bearer_is_401(person):
    for v in ("stu_" + "0" * 43, "not-a-token", "stu_short"):
        assert bearer(v).get("/api/projects").status_code == 401


# --- 2.3 ------------------------------------------------------------------------------------------

def test_read_only_token_write_is_403_naming_the_scope(person):
    p = person.project("Lighthouse")
    c = bearer(issue(person, scopes=("read",))["value"])
    assert c.get(f"/api/projects/{p['id']}").status_code == 200
    r = c.patch(f"/api/projects/{p['id']}", json={"title": "Renamed"})
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "missing_scope" and r.json()["scope"] == "write" and "write" in r.json()["detail"]


def test_demoted_owner_loses_rights_on_the_next_request(person):
    director = new_member(person, "director", "Dee")
    c = bearer(issue(director)["value"])
    assert c.post("/api/projects", json={"title": "Before"}).status_code == 201
    set_role(person, director, "reviewer")
    r = c.post("/api/projects", json={"title": "After"})
    assert r.status_code == 403 and r.json()["permission"] == "projects.create", r.text


def test_project_bound_token_answers_404_elsewhere(person):
    a, b = person.project("A"), person.project("B")
    c = bearer(issue(person, project_id=a["id"])["value"])
    assert c.get(f"/api/projects/{a['id']}").status_code == 200
    assert c.get(f"/api/projects/{b['id']}").status_code == 404
    assert c.get(f"/api/projects/{b['id']}/desk").status_code == 404
    assert c.patch(f"/api/projects/{b['id']}", json={"title": "x"}).status_code == 404


def test_token_reaches_only_its_own_workspace(person, other):
    from peoplehelpers import join
    own = other.project("Other's own film")  # in other's own workspace
    join(other, person, "producer")  # other now also works in person's workspace, which is active
    shared = person.project("Shared")
    tok = bearer(issue(other)["value"])  # issued in person's workspace
    assert tok.get(f"/api/projects/{shared['id']}").status_code == 200
    assert tok.get(f"/api/projects/{own['id']}").status_code == 404
    assert other.client.get(f"/api/projects/{own['id']}").status_code == 200  # the browser still can


def test_routes_without_a_permission_are_closed_to_tokens(person):
    c = bearer(issue(person, scopes=("read", "write", "generate", "review"))["value"])
    for method, path in (("get", "/api/auth/me"), ("get", "/api/home"), ("post", "/api/auth/signout")):
        r = getattr(c, method)(path)
        assert r.status_code in (401, 403), (path, r.status_code, r.text)
        assert r.status_code != 200


def test_every_permission_is_mapped_or_denied():
    """The registry walk: a new permission must say whether tokens may use it, and with which scope."""
    from studio.main import app  # noqa: F401  (imports every module that registers permissions)
    unmapped = sorted(set(PERMISSIONS) - set(scopes.SCOPE_OF) - scopes.TOKEN_DENIED)
    assert unmapped == [], f"add these to studio.tokens.scopes SCOPE_OF or TOKEN_DENIED: {unmapped}"
    assert not (set(scopes.SCOPE_OF) & scopes.TOKEN_DENIED)
    assert set(scopes.SCOPE_OF.values()) <= set(scopes.SCOPES)


def test_registry_walk_fails_on_an_unmapped_permission():
    from studio.people import permissions
    name = permissions.register("test.unmapped_for_tokens", (Role.owner,), "A permission nobody mapped.")
    try:
        unmapped = set(PERMISSIONS) - set(scopes.SCOPE_OF) - scopes.TOKEN_DENIED
        assert name in unmapped
        with pytest.raises(Exception):
            scopes.check(type("A", (), {"scopes": frozenset(scopes.SCOPES)})(), name)  # default deny
    finally:
        permissions.PERMISSIONS.pop(name)
        permissions.DESCRIPTIONS.pop(name)


# --- 2.4 ------------------------------------------------------------------------------------------

def test_whoami_with_a_valid_and_a_revoked_token(person):
    p = person.project("Bound")
    made = issue(person, scopes=("read", "write"), project_id=p["id"])
    c = bearer(made["value"])
    r = c.get("/api/tokens/whoami")
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["owner"]["id"] == uid(person) and me["workspace"]["id"] == person.company_id
    assert me["scopes"] == ["read", "write"] and me["project"] == {"id": p["id"], "title": "Bound"}
    assert me["role"] == "owner" and me["token_name"] == "Claude laptop"
    assert 0 < me["tool_count"]
    full = bearer(issue(person, scopes=("read", "write", "generate", "review"))["value"]).get("/api/tokens/whoami")
    assert full.json()["tool_count"] > me["tool_count"]  # approve_quote and the approvals need more scopes
    calls = person.client.get("/api/agent/calls", params={"token_id": made["token"]["id"]}).json()
    assert calls and calls[0]["tool"] == "whoami"
    person.client.post(f"/api/tokens/{made['token']['id']}/revoke")
    r = c.get("/api/tokens/whoami")
    assert r.status_code == 401 and r.headers.get("www-authenticate") == "Bearer"
    from studio.main import app
    assert TestClient(app).get("/api/tokens/whoami").status_code == 401
