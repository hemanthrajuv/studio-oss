# SPDX-License-Identifier: AGPL-3.0-or-later
"""Share routes and guest visibility on the asset routes (people-and-roles 3.2)."""
import pytest

from peoplehelpers import new_member, uid

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40


def upload(person, project_id, name):
    r = person.client.post(f"/api/projects/{project_id}/assets", files={"file": (name, PNG, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def scene(person):
    producer = new_member(person, "producer", "Pat Producer")
    client = new_member(person, "client", "Cleo Client")
    project = person.project("Client film")
    pid = project["id"]
    assert person.client.post(f"/api/projects/{pid}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assets = [upload(person, pid, f"frame{i}.png") for i in range(3)]
    return producer, client, pid, assets


def share(by, pid, client, *asset_ids):
    return by.client.post(f"/api/projects/{pid}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "asset", "item_id": a} for a in asset_ids]})


def asset_ids(person, pid):
    r = person.client.get(f"/api/projects/{pid}/assets")
    assert r.status_code == 200, r.text
    return {a["id"] for a in r.json()}


def test_client_sees_only_the_shared_asset(scene):
    producer, client, pid, assets = scene
    assert asset_ids(client, pid) == set()
    r = share(producer, pid, client, assets[0])
    assert r.status_code == 201, r.text
    assert r.json()[0]["shared_by"] == uid(producer) and r.json()[0]["shared_at"]
    assert asset_ids(client, pid) == {assets[0]}
    assert asset_ids(producer, pid) == set(assets)
    assert client.client.get(f"/api/assets/{assets[0]}/url").status_code == 200
    assert client.client.get(f"/api/projects/{pid}").json()["title"] == "Client film"


def test_unshared_asset_by_id_is_404(scene):
    producer, client, pid, assets = scene
    share(producer, pid, client, assets[0])
    assert client.client.get(f"/api/assets/{assets[1]}/url").status_code == 404


def test_revoke_one_keeps_the_others(scene):
    producer, client, pid, assets = scene
    created = share(producer, pid, client, assets[0], assets[1]).json()
    assert asset_ids(client, pid) == {assets[0], assets[1]}
    listed = producer.client.get(f"/api/projects/{pid}/shares").json()
    assert {(s["item_id"], s["user_name"], s["shared_by_name"]) for s in listed} == {
        (assets[0], "Cleo Client", "Pat Producer"), (assets[1], "Cleo Client", "Pat Producer")}
    first = next(s for s in created if s["item_id"] == assets[0])
    r = producer.client.post(f"/api/shares/{first['id']}/revoke")
    assert r.status_code == 200 and r.json()["revoked_at"] and r.json()["revoked_by"] == uid(producer)
    assert client.client.get(f"/api/assets/{assets[0]}/url").status_code == 404
    assert client.client.get(f"/api/assets/{assets[1]}/url").status_code == 200
    assert asset_ids(client, pid) == {assets[1]}
    assert [s["item_id"] for s in producer.client.get(f"/api/projects/{pid}/shares").json()] == [assets[1]]
    assert len(producer.client.get(f"/api/projects/{pid}/shares?include_revoked=true").json()) == 2


def test_removing_the_client_from_the_project_revokes_all_and_hides_it(scene):
    producer, client, pid, assets = scene
    share(producer, pid, client, *assets)
    assert producer.client.delete(f"/api/projects/{pid}/members/{uid(client)}").status_code == 204
    assert pid not in {p["id"] for p in client.client.get("/api/projects").json()}
    assert client.client.get(f"/api/projects/{pid}").status_code == 404
    assert client.client.get(f"/api/projects/{pid}/assets").status_code == 404
    assert client.client.get(f"/api/assets/{assets[0]}/url").status_code == 404
    assert producer.client.get(f"/api/projects/{pid}/shares").json() == []


def test_sharing_with_a_non_member_of_the_project_is_422(scene, person):
    producer, _, pid, assets = scene
    artist = new_member(person, "artist")  # in the workspace, no role on the project
    r = share(producer, pid, artist, assets[0])
    assert r.status_code == 422
    assert producer.client.get(f"/api/projects/{pid}/shares").json() == []


def test_bad_items_are_422(scene, person):
    producer, client, pid, assets = scene
    other_project = person.project("Other")
    foreign = upload(person, other_project["id"], "other.png")
    assert share(producer, pid, client, foreign).status_code == 422
    r = producer.client.post(f"/api/projects/{pid}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "keyframe", "item_id": assets[0]}]})
    assert r.status_code == 422


def test_sharing_twice_keeps_one_share(scene):
    producer, client, pid, assets = scene
    a = share(producer, pid, client, assets[0]).json()[0]
    b = share(producer, pid, client, assets[0]).json()[0]
    assert a["id"] == b["id"]


def test_only_share_managers_may_share_or_revoke(scene, person):
    producer, client, pid, assets = scene
    artist = new_member(person, "artist")
    r = share(artist, pid, client, assets[0])
    assert r.status_code == 403 and r.json()["permission"] == "shares.manage"
    s = share(producer, pid, client, assets[0]).json()[0]
    assert artist.client.post(f"/api/shares/{s['id']}/revoke").status_code == 403
    assert client.client.post(f"/api/shares/{s['id']}/revoke").status_code == 403
    assert asset_ids(client, pid) == {assets[0]}
