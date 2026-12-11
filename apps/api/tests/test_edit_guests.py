# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guests (clients, outside reviewers) on timelines and renders: only shared shots, only allowlisted fields.
One test per read route: GET /projects/{id}/timeline, /timelines/{id}/versions, /timelines/{id}/versions/{n},
/timelines/{id}/renders and /renders/{id}."""
import pytest

from editfixtures import needs_ffmpeg
from jobhelpers import clear_queue
from peoplehelpers import new_member, uid
from test_edit_render import Project

pytestmark = needs_ffmpeg

CLIP_KEYS = {"id", "shot_id", "at", "src_in", "src_out", "source"}
RENDER_CLIP_KEYS = {"track", "kind", "clip_id", "at", "src_in", "src_out", "shot_id", "shot_code", "take_id",
                    "take_n", "take_slot"}


@pytest.fixture(autouse=True)
def _quiet_queue():
    clear_queue()
    yield
    clear_queue()


@pytest.fixture
def setup(person):
    pr = Project(person)  # shots 10A, 12B, 13A on V1, music on A2
    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{pr.project}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    share(person, pr, client, "10A", "12B")  # 13A is not shared
    return pr, client


def share(person, pr, client, *codes):
    r = person.client.post(f"/api/projects/{pr.project}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "shot", "item_id": pr.shots[c]} for c in codes]})
    assert r.status_code == 201, r.text


def _video_clips(d: dict) -> list[dict]:
    return next(t for t in d["tracks"] if t["kind"] == "video")["clips"]


def _check_doc(pr, d: dict) -> None:
    v = _video_clips(d)
    assert [c["id"] for c in v] == ["10A", "12B"]  # 13A hidden
    for t in d["tracks"]:
        for c in t["clips"]:
            assert set(c) <= CLIP_KEYS
            assert set(c["source"]) <= {"type", "take_id", "version", "clip_id"}
    assert pr.shots["13A"] not in str(d) and pr.takes["13A"] not in str(d)
    assert d["markers"] == []


def test_guest_timeline(setup):
    pr, client = setup
    t = client.client.get(f"/api/projects/{pr.project}/timeline").json()
    _check_doc(pr, t["doc"])
    assert t["needs_look"] == {} and t["note"] is None and t["via"] is None and t["saved_by"] is None
    team = pr.p.client.get(f"/api/projects/{pr.project}/timeline").json()
    assert [c["id"] for c in _video_clips(team["doc"])] == ["10A", "12B", "13A"] and team["note"]


def test_a_clip_claiming_a_shared_shot_with_an_unshared_take_is_hidden(setup):
    pr, client = setup
    base = pr.p.client.get(f"/api/projects/{pr.project}/timeline").json()["version"]
    r = pr.p.client.post(f"/api/timelines/{pr.tid}/edits", json={"base_version": base, "ops": [
        {"op": "insert", "track": "V1", "id": "fake", "shot_id": pr.shots["10A"], "at": 200, "src_in": 0,
         "src_out": 12, "source": {"type": "take", "take_id": pr.takes["13A"]}}]})
    assert r.status_code == 201, r.text
    t = client.client.get(f"/api/projects/{pr.project}/timeline").json()
    assert "fake" not in [c["id"] for c in _video_clips(t["doc"])]
    assert pr.takes["13A"] not in str(t)


def test_sound_clips_keep_only_their_place_and_source_type(setup):
    pr, client = setup
    t = client.client.get(f"/api/projects/{pr.project}/timeline").json()
    music = next(tr for tr in t["doc"]["tracks"] if tr["kind"] == "music")["clips"]
    assert len(music) == 1 and music[0]["source"] == {"type": "asset"} and music[0]["shot_id"] is None


def test_guest_version_list(setup):
    pr, client = setup
    vs = client.client.get(f"/api/timelines/{pr.tid}/versions").json()
    assert vs and all(v["note"] == "" and v["via"] == "" and v["created_by"] is None for v in vs)
    assert vs[0]["clip_count"] == 3  # 10A, 12B and the music; 13A not counted
    assert pr.p.client.get(f"/api/timelines/{pr.tid}/versions").json()[0]["clip_count"] == 4


def test_guest_version_doc(setup):
    pr, client = setup
    v = client.client.get(f"/api/timelines/{pr.tid}/versions/1").json()
    _check_doc(pr, v["doc"])
    assert v["note"] == "" and v["created_by"] is None


def test_guest_render_list_and_detail(setup):
    pr, client = setup
    r = pr.render("preview")
    assert r["state"] == "ready"
    # 13A is in the render and not shared: the guest does not see the render at all
    assert client.client.get(f"/api/timelines/{pr.tid}/renders").json() == []
    assert client.client.get(f"/api/renders/{r['id']}").status_code == 404
    share(pr.p, pr, client, "13A")
    listed = client.client.get(f"/api/timelines/{pr.tid}/renders").json()
    assert [x["id"] for x in listed] == [r["id"]] and listed[0]["job_id"] is None and listed[0]["error"] is None
    d = client.client.get(f"/api/renders/{r['id']}").json()
    assert d["ffmpeg_cmd"] is None and d["job_id"] is None and d["error"] is None
    assert set(d["settings"]) == {"output"} and set(d["settings"]["output"]) == {"width", "height", "fps"}
    assert [c["clip_id"] for c in d["clips"]] == ["10A", "12B", "13A"]
    assert all(set(c) <= RENDER_CLIP_KEYS for c in d["clips"])
    assert "model_id" not in str(d) and "provider_id" not in str(d) and "mock:video" not in str(d)
    assert d["media"]["url"]
    team = pr.p.client.get(f"/api/renders/{r['id']}").json()
    assert team["ffmpeg_cmd"] and team["clips"][0]["model_id"] == "mock:video"
