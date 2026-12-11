# SPDX-License-Identifier: AGPL-3.0-or-later
"""Solo and team mode, and renaming the workspace (people-and-roles 1.7)."""
from sqlalchemy import text

from peoplehelpers import new_member


def team(p) -> bool:
    r = p.client.get("/api/auth/me")
    assert r.status_code == 200
    return r.json()["workspace"]["team"]


def test_new_sign_up_is_solo(person):
    ws = person.me["workspace"]
    assert ws["team"] is False and ws["role"] == "owner" and ws["org_id"] == person.org_id
    assert team(person) is False


def test_one_pending_invitation_makes_it_a_team_and_keeps_projects(person, database):
    project = person.project("Before the team")
    before = person.client.get("/api/projects").json()
    r = person.client.post("/api/invitations", json={"kind": "link", "role": "artist"})
    assert r.status_code == 201, r.text
    assert team(person) is True
    assert person.client.get("/api/projects").json() == before
    assert person.client.get(f"/api/projects/{project['id']}").json()["title"] == "Before the team"
    # revoking the only invitation goes back to solo
    assert person.client.post(f"/api/invitations/{r.json()['id']}/revoke").status_code == 200
    assert team(person) is False


def test_a_second_member_makes_it_a_team(person):
    artist = new_member(person, "artist")
    assert team(person) is True and team(artist) is True


def test_rename_workspace(person):
    r = person.client.patch("/api/workspace", json={"name": "Northlight Films"})
    assert r.status_code == 200, r.text
    assert r.json()["workspace"]["name"] == "Northlight Films"
    assert person.client.get("/api/auth/me").json()["workspace"]["name"] == "Northlight Films"
    assert person.client.patch("/api/workspace", json={"name": "  "}).status_code == 422


def test_only_owners_rename(person):
    producer = new_member(person, "producer")
    r = producer.client.patch("/api/workspace", json={"name": "Mine now"})
    assert r.status_code == 403 and r.json()["permission"] == "workspace.manage"
