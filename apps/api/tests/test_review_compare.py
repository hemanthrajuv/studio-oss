# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 4.1: GET /review/compare with signed media, fps, duration and the lineage diff."""
from reviewhelpers import keyframe, scene


def test_seed_only_difference_lists_only_the_seed(person):
    pid, sid, a = scene(person)
    b = keyframe(person, pid, sid, n=2, seed=777)
    r = person.client.get("/api/review/compare", params={"a": f"keyframe:{a}", "b": f"keyframe:{b}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["diff"] == [{"field": "seed", "a": 101, "b": 777}]
    for side in ("a", "b"):
        assert body[side]["media"]["url"].startswith("/api/media/")
        assert body[side]["fps"] is None and body[side]["duration"] is None
    assert person.client.get(body["a"]["media"]["url"]).status_code == 200


def test_prompt_and_model_differences_are_listed(person):
    pid, sid, a = scene(person)
    b = keyframe(person, pid, sid, n=2, seed=101, prompt="Nell drops the lamp", model="mock:other")
    diff = person.client.get("/api/review/compare", params={"a": f"keyframe:{a}", "b": f"keyframe:{b}"}).json()["diff"]
    assert [d["field"] for d in diff] == ["prompt_typed", "prompt_sent", "model"]


def test_cross_tenant_subject_is_404(person, other):
    _, _, mine = scene(person)
    _, _, theirs = scene(other)
    r = person.client.get("/api/review/compare", params={"a": f"keyframe:{mine}", "b": f"keyframe:{theirs}"})
    assert r.status_code == 404
    r = person.client.get("/api/review/compare", params={"a": "keyframe", "b": f"keyframe:{mine}"})
    assert r.status_code == 404


def test_a_client_compares_shared_pictures_without_the_lineage_diff(person):
    from peoplehelpers import new_member, uid
    pid, sid, a = scene(person)
    b = keyframe(person, pid, sid, n=2, seed=777)
    client = new_member(person, "client")
    assert person.client.post(f"/api/projects/{pid}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code in (200, 201)
    params = {"a": f"keyframe:{a}", "b": f"keyframe:{b}"}
    assert client.client.get("/api/review/compare", params=params).status_code == 404  # shot not shared
    r = person.client.post(f"/api/projects/{pid}/shares", json={"user_id": uid(client),
                                                                "items": [{"item_type": "shot", "item_id": sid}]})
    assert r.status_code in (200, 201), r.text
    r = client.client.get("/api/review/compare", params=params)
    assert r.status_code == 200, r.text
    assert r.json()["diff"] == [] and r.json()["a"]["media"]["url"]
