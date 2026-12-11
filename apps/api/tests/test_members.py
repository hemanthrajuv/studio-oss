# SPDX-License-Identifier: AGPL-3.0-or-later
"""Workspace members: list, change role, remove (people-and-roles 1.5)."""
from peoplehelpers import new_member, uid


def role_of(owner, user_id):
    return next(m["role"] for m in owner.client.get("/api/members").json() if m["user_id"] == user_id)


def test_list_members(person):
    artist = new_member(person, "artist", "Ann Artist")
    r = person.client.get("/api/members")
    assert r.status_code == 200
    got = {m["user_id"]: m["role"] for m in r.json()}
    assert got == {uid(person): "owner", uid(artist): "artist"}
    assert artist.client.get("/api/members").status_code == 200  # members.view


def test_unknown_role_is_422_and_unchanged(person):
    artist = new_member(person, "artist")
    r = person.client.patch(f"/api/members/{uid(artist)}", json={"role": "member"})
    assert r.status_code == 422
    assert role_of(person, uid(artist)) == "artist"


def test_artist_cannot_manage_producer_can(person):
    artist = new_member(person, "artist")
    producer = new_member(person, "producer")
    r = artist.client.patch(f"/api/members/{uid(producer)}", json={"role": "reviewer"})
    assert r.status_code == 403 and r.json()["permission"] == "members.manage"
    assert role_of(person, uid(producer)) == "producer"
    r = producer.client.patch(f"/api/members/{uid(artist)}", json={"role": "editor"})
    assert r.status_code == 200 and r.json()["role"] == "editor"


def test_producer_cannot_make_or_unmake_an_owner(person):
    producer = new_member(person, "producer")
    artist = new_member(person, "artist")
    r = producer.client.patch(f"/api/members/{uid(artist)}", json={"role": "owner"})
    assert r.status_code == 403 and r.json()["permission"] == "members.manage_owners"
    r = producer.client.patch(f"/api/members/{uid(person)}", json={"role": "artist"})
    assert r.status_code == 403
    assert producer.client.delete(f"/api/members/{uid(person)}").status_code == 403
    assert role_of(person, uid(artist)) == "artist" and role_of(person, uid(person)) == "owner"


def test_last_owner_cannot_demote_or_leave(person):
    r = person.client.patch(f"/api/members/{uid(person)}", json={"role": "producer"})
    assert r.status_code == 409 and "owner" in r.json()["detail"]
    assert person.client.delete(f"/api/members/{uid(person)}").status_code == 409
    second = new_member(person, "producer")
    assert person.client.patch(f"/api/members/{uid(second)}", json={"role": "owner"}).status_code == 200
    assert person.client.patch(f"/api/members/{uid(person)}", json={"role": "producer"}).status_code == 200
    assert role_of(second, uid(person)) == "producer"


def test_demoted_users_next_request_is_403(person):
    producer = new_member(person, "producer")
    project = person.project()
    assert producer.client.patch(f"/api/projects/{project['id']}", json={"title": "Mine"}).status_code == 200
    assert person.client.patch(f"/api/members/{uid(producer)}", json={"role": "reviewer"}).status_code == 200
    r = producer.client.patch(f"/api/projects/{project['id']}", json={"title": "Again"})
    assert r.status_code == 403 and r.json()["permission"] == "projects.edit"


def test_removed_users_next_request_is_404_and_work_stays(person, database):
    from sqlalchemy import text
    producer = new_member(person, "producer")
    project = producer.project("Made by the producer")
    assert person.client.delete(f"/api/members/{uid(producer)}").status_code == 204
    assert producer.client.get(f"/api/projects/{project['id']}").status_code == 404
    assert project["id"] not in {p["id"] for p in producer.client.get("/api/projects").json()}
    assert uid(producer) not in {m["user_id"] for m in person.client.get("/api/members").json()}
    with database.connect() as c:
        created_by = c.execute(text("select created_by::text from projects where id = :p"),
                               {"p": project["id"]}).scalar()
    assert created_by == uid(producer)
    assert person.client.get(f"/api/projects/{project['id']}").status_code == 200


def test_member_of_another_workspace_is_404(person, other):
    assert person.client.patch(f"/api/members/{uid(other)}", json={"role": "artist"}).status_code == 404
    assert person.client.delete(f"/api/members/{uid(other)}").status_code == 404
