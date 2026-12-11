# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guests never see team internals (people-and-roles 3.3): members, spend and invitations answer 403 to a
client, and anything about a project they are not on answers 404."""
import pytest

from peoplehelpers import new_member, uid


@pytest.fixture
def guest(person):
    client = new_member(person, "client", "Cleo Client")
    mine, other = person.project("Client film"), person.project("Internal")
    assert person.client.post(f"/api/projects/{mine['id']}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    return client, mine["id"], other["id"]


FORBIDDEN = [
    ("get", "/api/members", None, "members.view"),
    ("patch", "/api/members/{owner}", {"role": "client"}, "members.manage"),
    ("delete", "/api/members/{owner}", None, "members.manage"),
    ("get", "/api/invitations", None, "members.manage"),
    ("post", "/api/invitations", {"kind": "link", "role": "client"}, "members.manage"),
    ("get", "/api/spend", None, "spend.view_all"),
    ("get", "/api/spend?project_id={mine}", None, "spend.view_all"),
    ("get", "/api/spend.csv", None, "spend.view_all"),
    ("get", "/api/me/usage", None, "spend.view_own"),
    ("get", "/api/projects/{mine}/members", None, "members.manage"),
    ("post", "/api/projects/{mine}/members", {"user_id": "{guest}", "role": "producer"}, "members.manage"),
    ("get", "/api/projects/{mine}/shares", None, "shares.manage"),
    ("patch", "/api/workspace", {"name": "x"}, "workspace.manage"),
]

NOT_FOUND = [
    ("get", "/api/projects/{other}"),
    ("get", "/api/projects/{other}/members"),
    ("get", "/api/projects/{other}/shares"),
    ("get", "/api/projects/{other}/assets"),
    ("get", "/api/me/permissions?project_id={other}"),
]


def fill(s, person, client, mine, other):
    return s.format(owner=uid(person), guest=uid(client), mine=mine, other=other)


@pytest.mark.parametrize("method,path,body,permission", FORBIDDEN)
def test_client_is_refused_team_internals(person, guest, method, path, body, permission):
    client, mine, other = guest
    url = fill(path, person, client, mine, other)
    if body is not None:
        body = {k: fill(v, person, client, mine, other) if isinstance(v, str) else v for k, v in body.items()}
    r = getattr(client.client, method)(url, **({"json": body} if body is not None else {}))
    assert r.status_code == 403, (url, r.status_code, r.text)
    assert r.json()["permission"] == permission


@pytest.mark.parametrize("method,path", NOT_FOUND)
def test_other_projects_are_404(person, guest, method, path):
    client, mine, other = guest
    r = getattr(client.client, method)(fill(path, person, client, mine, other))
    assert r.status_code == 404, (path, r.text)


def test_guest_still_sees_their_project(guest):
    client, mine, _ = guest
    assert client.client.get(f"/api/projects/{mine}").status_code == 200
    assert client.client.get(f"/api/me/permissions?project_id={mine}").json()["project_role"] == "client"
