# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 5.1, 5.2: frame comments with drawings, threads, resolve, the client member limited
to shared items, comments staying with their version, and comment to task."""
import uuid

import pytest

from peoplehelpers import new_member, uid
from reviewhelpers import keyframe, scene
from studio.review import subjects

CIRCLE = [{"kind": "circle", "points": [[0.4, 0.3], [0.5, 0.4]], "color": "#ff0000"}]


@pytest.fixture
def video_kind():
    """A video subject (24 fps, 5 s) standing in for a take, the way takes-and-edits registers `take`."""
    project = {}

    def load(db, i):
        if i not in project:
            return None
        pid, sid = project[i]
        return subjects.Subject(kind="take", id=i, project_id=pid, shot_id=sid, media_id=None, label="Take 12B 2",
                                fps=24.0, duration=5.0, is_video=True)
    before = subjects.kind_of("take")
    subjects.register("take", load, lambda db, auth, s: True)
    yield project
    subjects._KINDS.pop("take", None)
    if before is not None:
        subjects._KINDS["take"] = before


def comment(p, kind, sid, **body):
    return p.client.post(f"/api/review/{kind}/{sid}/comments", json=body)


def test_frame_comment_with_drawing_and_time(person, video_kind):
    pid, sid, _ = scene(person)
    tid = uuid.uuid4()
    video_kind[tid] = (uuid.UUID(pid), uuid.UUID(sid))
    r = comment(person, "take", tid, body="hand clips the lamp", frame=57, x=0.45, y=0.35, drawing=CIRCLE)
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["frame"], c["time_s"], c["x"], c["y"]) == (57, 2.375, 0.45, 0.35)
    assert c["drawing"][0]["points"] == [[0.4, 0.3], [0.5, 0.4]] and c["author"]["name"] == person.name
    assert comment(person, "take", tid, body="past the end", frame=120).status_code == 400
    assert comment(person, "take", tid, body="x", drawing=[{"points": [[1.2, 0.1]]}]).status_code == 422
    assert comment(person, "take", tid, body="half a point", x=0.5).status_code == 400


def test_keyframe_comment_has_no_frame(person):
    _, _, kid = scene(person)
    assert comment(person, "keyframe", kid, body="lamp too big", frame=3).status_code == 400
    r = comment(person, "keyframe", kid, body="lamp too big", x=0.2, y=0.8)
    assert r.status_code == 201 and r.json()["frame"] is None


def test_threads_resolve_reopen_and_edit_own(person):
    _, _, kid = scene(person)
    editor = new_member(person, "editor", "Eddie Editor")
    top = comment(person, "keyframe", kid, body="face is soft").json()
    reply = comment(editor, "keyframe", kid, body="will fix", parent_id=top["id"])
    assert reply.status_code == 201, reply.text
    assert editor.client.patch(f"/api/comments/{top['id']}", json={"body": "hijack"}).status_code == 403
    assert person.client.patch(f"/api/comments/{top['id']}", json={"body": "face is very soft"}).json()["edited_at"]
    r = editor.client.patch(f"/api/comments/{top['id']}", json={"resolved": True})
    assert r.status_code == 200 and r.json()["resolved_by"]["name"] == "Eddie Editor"
    got = person.client.get(f"/api/review/keyframe/{kid}/comments").json()
    assert got["open"] == [] and [c["body"] for c in got["resolved"][0]["replies"]] == ["will fix"]
    assert person.client.get(f"/api/review/keyframe/{kid}").json()["comments"] == {"open": 0, "resolved": 1}
    person.client.patch(f"/api/comments/{top['id']}", json={"resolved": False})
    assert len(person.client.get(f"/api/review/keyframe/{kid}/comments").json()["open"]) == 1


def test_client_member_comments_only_on_shared_items(person):
    pid, sid, kid = scene(person)
    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{pid}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code in (200, 201)
    assert comment(client, "keyframe", kid, body="love it").status_code == 404
    assert client.client.get(f"/api/review/keyframe/{kid}/comments").status_code == 404
    r = person.client.post(f"/api/projects/{pid}/shares",
                           json={"user_id": uid(client), "items": [{"item_type": "shot", "item_id": sid}]})
    assert r.status_code in (200, 201), r.text
    assert comment(client, "keyframe", kid, body="love it").status_code == 201
    other_shot_kf = keyframe(person, pid, __import__("reviewhelpers").shot(person, pid, "13A"), seed=5)
    assert comment(client, "keyframe", other_shot_kf, body="and this?").status_code == 404


def test_other_tenant_cannot_read_or_comment(person, other):
    _, _, kid = scene(person)
    c = comment(person, "keyframe", kid, body="mine").json()
    assert comment(other, "keyframe", kid, body="theirs").status_code == 404
    assert other.client.patch(f"/api/comments/{c['id']}", json={"resolved": True}).status_code == 404


def test_comments_stay_with_their_version(person):
    pid, sid, kid = scene(person)
    comment(person, "keyframe", kid, body="hand clips the lamp")
    newer = keyframe(person, pid, sid, n=2, seed=303, parent_id=kid)
    got = person.client.get(f"/api/review/keyframe/{newer}/comments").json()
    assert got["open"] == [] and got["resolved"] == []
    assert got["previous"] == {"kind": "keyframe", "id": kid, "label": "Keyframe 12B v1", "comments": 1}


def test_comment_becomes_a_task_for_the_artist(person):
    pid, sid, kid = scene(person)
    producer = new_member(person, "producer", "Pat Producer")
    artist = new_member(person, "artist", "Ari Artist")
    c = comment(producer, "keyframe", kid, body="hand clips the lamp", x=0.5, y=0.5).json()
    r = producer.client.post(f"/api/comments/{c['id']}/task",
                             json={"assignee_id": uid(artist), "due_on": "2026-12-18"})
    assert r.status_code == 201, r.text
    task = r.json()["task"]
    assert task["title"] == "hand clips the lamp" and task["status"] == "todo"
    assert task["assignee_id"] == uid(artist) and task["due_on"] == "2026-12-18"
    board = producer.client.get(f"/api/projects/{pid}/tasks").json()
    t = next(x for x in board if x["id"] == task["id"])
    assert t["link_type"] == "shot" and t["link_id"] == sid and c["id"] in t["notes"]
    mine = artist.client.get("/api/me/tasks").json()
    assert task["id"] in str(mine)
    shown = producer.client.get(f"/api/review/keyframe/{kid}/comments").json()["open"][0]
    assert shown["task"]["id"] == task["id"]
    assert producer.client.post(f"/api/comments/{c['id']}/task", json={}).status_code == 409


def test_comment_to_task_needs_tasks_edit(person):
    _, _, kid = scene(person)
    reviewer = new_member(person, "reviewer", "Rae Reviewer")
    c = comment(reviewer, "keyframe", kid, body="too dark").json()
    r = reviewer.client.post(f"/api/comments/{c['id']}/task", json={})
    assert r.status_code == 403 and r.json()["permission"] == "tasks.edit"
    artist = new_member(person, "artist", "Ari Artist")
    other = new_member(person, "editor", "Eddie")
    r = artist.client.post(f"/api/comments/{c['id']}/task", json={"assignee_id": uid(other)})
    assert r.status_code == 403 and r.json()["permission"] == "tasks.assign"
