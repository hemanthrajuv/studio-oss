# SPDX-License-Identifier: AGPL-3.0-or-later
"""Project roles and /me/permissions (people-and-roles 1.6)."""
from peoplehelpers import new_member, uid
from studio.people.permissions import PERMISSIONS, Role


def row(role: str) -> list[str]:
    return sorted(p for p, roles in PERMISSIONS.items() if Role(role) in roles)


def perms(p, project_id=None) -> dict:
    r = p.client.get("/api/me/permissions", params={"project_id": project_id} if project_id else None)
    assert r.status_code == 200, r.text
    return r.json()


def test_artist_promoted_to_director_on_one_project(person):
    artist = new_member(person, "artist")
    p, q = person.project("P"), person.project("Q")
    r = person.client.post(f"/api/projects/{p['id']}/members", json={"user_id": uid(artist), "role": "director"})
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "director" and r.json()["workspace_role"] == "artist"
    assert "content.approve" in perms(artist, p["id"])["permissions"]
    assert "content.approve" not in perms(artist, q["id"])["permissions"]
    assert "content.approve" not in perms(artist)["permissions"]
    # a director may edit the project it is director of, an artist may not edit the other
    assert artist.client.patch(f"/api/projects/{p['id']}", json={"title": "P2"}).status_code == 200
    assert artist.client.patch(f"/api/projects/{q['id']}", json={"title": "Q2"}).status_code == 403


def test_permissions_response_equals_the_table_row(person):
    director = new_member(person, "artist")
    project = person.project()
    person.client.post(f"/api/projects/{project['id']}/members", json={"user_id": uid(director), "role": "director"})
    got = perms(director, project["id"])
    assert got["project_role"] == "director" and got["workspace_role"] == "artist"
    assert got["permissions"] == row("director")
    assert perms(director)["permissions"] == row("artist")
    assert perms(person)["permissions"] == row("owner")


def test_client_lists_only_their_projects(person):
    client = new_member(person, "client")
    mine, theirs = person.project("Shared with client"), person.project("Internal")
    assert person.client.post(f"/api/projects/{mine['id']}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert [p["id"] for p in client.client.get("/api/projects").json()] == [mine["id"]]
    assert client.client.get(f"/api/projects/{mine['id']}").status_code == 200
    assert client.client.get(f"/api/projects/{theirs['id']}").status_code == 404
    assert client.client.get("/api/me/permissions", params={"project_id": theirs["id"]}).status_code == 404
    assert client.client.patch(f"/api/projects/{mine['id']}", json={"title": "x"}).status_code == 403


def test_removing_the_project_role(person):
    client = new_member(person, "client")
    project = person.project()
    person.client.post(f"/api/projects/{project['id']}/members", json={"user_id": uid(client), "role": "client"})
    listed = person.client.get(f"/api/projects/{project['id']}/members").json()
    assert [m["user_id"] for m in listed] == [uid(client)]
    assert person.client.delete(f"/api/projects/{project['id']}/members/{uid(client)}").status_code == 204
    assert client.client.get("/api/projects").json() == []
    assert client.client.get(f"/api/projects/{project['id']}").status_code == 404


def test_project_member_rules(person, other):
    producer = new_member(person, "producer")
    artist = new_member(person, "artist")
    project = person.project()
    base = f"/api/projects/{project['id']}/members"
    assert person.client.post(base, json={"user_id": uid(other), "role": "artist"}).status_code == 422
    assert person.client.post(base, json={"user_id": uid(artist), "role": "boss"}).status_code == 422
    r = producer.client.post(base, json={"user_id": uid(artist), "role": "owner"})
    assert r.status_code == 403 and r.json()["permission"] == "members.manage_owners"
    assert producer.client.post(base, json={"user_id": uid(artist), "role": "editor"}).status_code == 201
    assert producer.client.post(base, json={"user_id": uid(artist), "role": "editor"}).status_code == 409
    assert producer.client.patch(f"{base}/{uid(artist)}", json={"role": "director"}).json()["role"] == "director"
    r = artist.client.get(base)  # a director on this project still lacks members.manage
    assert r.status_code == 403 and r.json()["permission"] == "members.manage"


def test_producer_cannot_give_an_owner_a_project_role(person):
    producer = new_member(person, "producer")
    project = person.project()
    base = f"/api/projects/{project['id']}/members"
    r = producer.client.post(base, json={"user_id": uid(person), "role": "client"})
    assert r.status_code == 403 and r.json()["permission"] == "members.manage_owners"
    assert person.client.get(f"/api/projects/{project['id']}").status_code == 200
    assert person.client.post(base, json={"user_id": uid(producer), "role": "editor"}).status_code == 201
    co_owner = new_member(person, "owner")
    assert person.client.post(base, json={"user_id": uid(co_owner), "role": "director"}).status_code == 201
    r = producer.client.patch(f"{base}/{uid(co_owner)}", json={"role": "reviewer"})
    assert r.status_code == 403
