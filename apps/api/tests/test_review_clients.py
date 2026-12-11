# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 6.1, 6.2: deliverables, rounds and links (team mode only), and link sessions for a
client without an account, which see only the current round's items and their own comments."""
import datetime as dt
import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from peoplehelpers import new_member
from reviewhelpers import keyframe, scene, shot
from studio.db import owner_engine

ALLOWED_GUEST_KEYS = {
    "title", "round", "items", "you", "csrf_token", "number", "decision", "decided_by_name", "decided_at", "kind", "id",
    "label", "is_video", "fps", "duration", "media", "url", "expires_at", "comments", "frame", "time_s", "x", "y",
    "body", "drawing", "parent_id", "author_name", "created_at", "replies", "points", "color", "width",
    "detail", "error",
}


def keys(obj) -> set[str]:
    if isinstance(obj, dict):
        out = set(obj)
        for v in obj.values():
            out |= keys(v)
        return out
    if isinstance(obj, list):
        return set().union(*(keys(v) for v in obj)) if obj else set()
    return set()


@pytest.fixture
def studio(person):
    """A team workspace: the owner, a producer, two finished keyframes in shot 12B and one in 13A."""
    producer = new_member(person, "producer", "Pat Producer")
    pid, sid, k1 = scene(person)
    k2 = keyframe(person, pid, sid, n=2, seed=202)
    k3 = keyframe(person, pid, shot(person, pid, "13A"), seed=303)
    return {"owner": person, "producer": producer, "project": pid, "k1": k1, "k2": k2, "k3": k3}


def deliver(p, pid, *kids, title="Keyframes, scenes 10–13"):
    r = p.client.post(f"/api/projects/{pid}/deliverables",
                      json={"title": title, "items": [{"kind": "keyframe", "id": k} for k in kids]})
    assert r.status_code == 201, r.text
    return r.json()


def link(p, did, **body):
    r = p.client.post(f"/api/deliverables/{did}/links", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def browser():
    from studio.main import app
    return TestClient(app)


def open_session(token, name="Cleo Client"):
    b = browser()
    r = b.post(f"/api/review-links/{token}/session", json={"name": name})
    if r.status_code == 201:
        b.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return b, r


# --- 6.1 ---------------------------------------------------------------------------------------------

def test_create_deliverable_lists_versions_in_order(studio):
    d = deliver(studio["producer"], studio["project"], studio["k2"], studio["k1"])
    cur = d["current_round"]
    assert cur["number"] == 1 and [i["id"] for i in cur["items"]] == [studio["k2"], studio["k1"]]
    assert d["status"] == "waiting, round 1"
    listed = studio["producer"].client.get(f"/api/projects/{studio['project']}/deliverables").json()
    assert [x["id"] for x in listed] == [d["id"]]


def test_round_two_closes_round_one_and_keeps_it(studio):
    p = studio["producer"]
    d = deliver(p, studio["project"], studio["k1"])
    r = p.client.post(f"/api/deliverables/{d['id']}/rounds",
                      json={"items": [{"kind": "keyframe", "id": studio["k2"]}]})
    assert r.status_code == 201, r.text
    got = r.json()
    assert got["current_round"]["number"] == 2 and [x["number"] for x in got["rounds"]] == [2, 1]
    assert got["rounds"][1]["closed_at"] is not None and got["rounds"][1]["items"][0]["id"] == studio["k1"]


def test_link_token_is_hashed_and_expires_in_14_days(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    assert lk["url"] == f"/r/{lk['token']}" and lk["valid"]
    exp = dt.datetime.fromisoformat(lk["expires_at"])
    assert abs((exp - dt.datetime.now(dt.UTC)) - dt.timedelta(days=14)) < dt.timedelta(minutes=5)
    with owner_engine().connect() as c:
        stored = c.execute(text("select token_hash from client_links where id = :l"), {"l": lk["id"]}).scalar()
        assert bytes(stored) == hashlib.sha256(lk["token"].encode()).digest()
        assert c.execute(text("select count(*) from client_links where encode(token_hash, 'escape') like :t"),
                         {"t": f"%{lk['token']}%"}).scalar() == 0
    assert "token" not in studio["producer"].client.get(f"/api/deliverables/{d['id']}").json()["links"][0]
    short = link(studio["producer"], d["id"], expires_in_days=2)
    exp = dt.datetime.fromisoformat(short["expires_at"])
    assert abs((exp - dt.datetime.now(dt.UTC)) - dt.timedelta(days=2)) < dt.timedelta(minutes=5)


def test_expired_link_shows_nothing(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    b, r = open_session(lk["token"])
    assert r.status_code == 201
    with owner_engine().begin() as c:
        c.execute(text("update client_links set expires_at = now() - interval '1 minute' where id = :l"),
                  {"l": lk["id"]})
    r = b.get("/api/review-link/round")
    assert r.status_code == 410 and r.json()["error"] == "link_invalid" and "items" not in r.json()
    assert open_session(lk["token"])[1].status_code == 410


def test_revoke_stops_an_open_session(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    b, _ = open_session(lk["token"])
    assert b.get("/api/review-link/round").status_code == 200
    r = studio["producer"].client.delete(f"/api/client-links/{lk['id']}")
    assert r.status_code == 200 and r.json()["valid"] is False
    assert b.get("/api/review-link/round").status_code == 410
    assert b.post("/api/review-link/decision", json={"decision": "approved"}).status_code == 410


def test_solo_workspace_gets_404(person):
    pid, _, kid = scene(person)
    r = person.client.post(f"/api/projects/{pid}/deliverables",
                           json={"title": "x", "items": [{"kind": "keyframe", "id": kid}]})
    assert r.status_code == 404
    assert person.client.get(f"/api/projects/{pid}/deliverables").status_code == 404


def test_solo_again_hides_existing_deliverables_and_links(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    with owner_engine().begin() as c:
        c.execute(text("delete from memberships where user_id = :u"), {"u": studio["producer"].me["user"]["id"]})
    assert studio["owner"].client.get(f"/api/deliverables/{d['id']}").status_code == 404
    assert open_session(lk["token"])[1].status_code == 410


def test_who_may_manage_and_cross_tenant(studio, other):
    artist = new_member(studio["owner"], "artist", "Ari")
    r = artist.client.post(f"/api/projects/{studio['project']}/deliverables",
                           json={"title": "x", "items": [{"kind": "keyframe", "id": studio["k1"]}]})
    assert r.status_code == 403 and r.json()["permission"] == "review.clients.manage"
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    assert artist.client.get(f"/api/deliverables/{d['id']}").status_code == 403
    assert other.client.get(f"/api/deliverables/{d['id']}").status_code == 404
    assert other.client.post(f"/api/deliverables/{d['id']}/links", json={}).status_code == 404
    _, _, theirs = scene(other)
    r = studio["producer"].client.post(f"/api/projects/{studio['project']}/deliverables",
                                       json={"title": "x", "items": [{"kind": "keyframe", "id": theirs}]})
    assert r.status_code == 404


# --- 6.2 ---------------------------------------------------------------------------------------------

def test_session_cookie_is_httponly_lax_and_scoped(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    b = browser()
    r = b.post(f"/api/review-links/{lk['token']}/session", json={"name": "  Cleo   Client "})
    assert r.status_code == 201 and r.json()["you"] == "Cleo Client"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("studio_review=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Path=/api/review-link" in cookie
    assert lk["token"] not in cookie
    assert browser().post(f"/api/review-links/{'x' * 43}/session", json={"name": "Eve"}).status_code == 404
    assert browser().get("/api/review-link/round").status_code == 404


def test_secure_cookie_follows_the_setting(studio, monkeypatch):
    from studio.config import get_settings
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    r = browser().post(f"/api/review-links/{lk['token']}/session", json={"name": "Cleo"})
    assert "Secure" in r.headers["set-cookie"]


def test_guest_sees_only_the_current_round_and_client_comments(studio):
    p = studio["producer"]
    d = deliver(p, studio["project"], studio["k1"])
    p.client.post(f"/api/review/keyframe/{studio['k1']}/comments", json={"body": "INTERNAL: soften the face"})
    lk = link(p, d["id"])
    b, _ = open_session(lk["token"])
    view = b.get("/api/review-link/round").json()
    assert view["title"] == "Keyframes, scenes 10–13" and view["round"]["number"] == 1
    assert [i["id"] for i in view["items"]] == [studio["k1"]] and view["items"][0]["comments"] == []
    assert b.get(view["items"][0]["media"]["url"]).status_code == 200
    r = b.post("/api/review-link/comments", json={"kind": "keyframe", "id": studio["k1"], "body": "Lamp too big",
                                                  "x": 0.3, "y": 0.6})
    assert r.status_code == 201, r.text
    assert r.json()["author_name"] == "Cleo Client"
    view = b.get("/api/review-link/round").json()
    assert [c["body"] for c in view["items"][0]["comments"]] == ["Lamp too big"]
    team = p.client.get(f"/api/review/keyframe/{studio['k1']}/comments").json()["open"]
    assert {c["body"]: c["client"] for c in team} == {"INTERNAL: soften the face": False, "Lamp too big": True}


def test_guessing_another_item_is_404(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    b, _ = open_session(lk["token"])
    for kid in (studio["k2"], studio["k3"], str(uuid.uuid4())):
        r = b.post("/api/review-link/comments", json={"kind": "keyframe", "id": kid, "body": "hi"})
        assert r.status_code == 404, kid
    internal = studio["producer"].client.post(f"/api/review/keyframe/{studio['k1']}/comments",
                                              json={"body": "internal"}).json()
    r = b.post("/api/review-link/comments", json={"kind": "keyframe", "id": studio["k1"], "body": "reply",
                                                  "parent_id": internal["id"]})
    assert r.status_code == 404
    for path in (f"/api/review/keyframe/{studio['k1']}", f"/api/review/keyframe/{studio['k1']}/comments",
                 f"/api/projects/{studio['project']}/deliverables", f"/api/deliverables/{d['id']}"):
        assert b.get(path).status_code == 401, path


def test_one_decision_per_round_then_round_two(studio):
    p = studio["producer"]
    d = deliver(p, studio["project"], studio["k1"])
    lk = link(p, d["id"])
    b, _ = open_session(lk["token"])
    r = b.post("/api/review-link/decision", json={"decision": "changes"})
    assert r.status_code == 200 and r.json()["round"]["decision"] == "changes"
    again = b.post("/api/review-link/decision", json={"decision": "approved"})
    assert again.status_code == 409 and again.json()["error"] == "already_decided"
    got = p.client.get(f"/api/deliverables/{d['id']}").json()
    assert got["status"] == "changes requested, round 1" and got["current_round"]["decided_by_name"] == "Cleo Client"
    p.client.post(f"/api/deliverables/{d['id']}/rounds", json={"items": [{"kind": "keyframe", "id": studio["k2"]}]})
    view = b.get("/api/review-link/round").json()
    assert view["round"]["number"] == 2 and view["round"]["decision"] is None
    assert [i["id"] for i in view["items"]] == [studio["k2"]]
    assert b.post("/api/review-link/comments", json={"kind": "keyframe", "id": studio["k1"],
                                                     "body": "old"}).status_code == 404
    assert b.post("/api/review-link/decision", json={"decision": "approved"}).status_code == 200
    assert p.client.get(f"/api/deliverables/{d['id']}").json()["status"] == "approved, round 2"


def test_unsafe_link_requests_need_the_csrf_token(studio):
    d = deliver(studio["producer"], studio["project"], studio["k1"])
    lk = link(studio["producer"], d["id"])
    b, _ = open_session(lk["token"])
    b.headers.pop("X-CSRF-Token")
    assert b.post("/api/review-link/decision", json={"decision": "approved"}).status_code == 403
    b.headers["X-CSRF-Token"] = "0" * 64
    assert b.post("/api/review-link/decision", json={"decision": "approved"}).status_code == 403


def test_guest_responses_carry_only_allowlisted_fields(studio):
    p = studio["producer"]
    p.client.post(f"/api/review/keyframe/{studio['k1']}/verdict", json={"verdict": "approved"})
    d = deliver(p, studio["project"], studio["k1"], studio["k2"])
    lk = link(p, d["id"])
    b, r = open_session(lk["token"])
    seen = keys(r.json())
    c = b.post("/api/review-link/comments", json={"kind": "keyframe", "id": studio["k1"], "body": "circle",
                                                  "drawing": [{"kind": "circle", "points": [[0.1, 0.1]]}]})
    seen |= keys(c.json())
    seen |= keys(b.post("/api/review-link/comments", json={"kind": "keyframe", "id": studio["k1"], "body": "re",
                                                           "parent_id": c.json()["id"]}).json())
    seen |= keys(b.get("/api/review-link/round").json())
    seen |= keys(b.post("/api/review-link/decision", json={"decision": "approved"}).json())
    seen |= keys(b.post("/api/review-link/decision", json={"decision": "approved"}).json())
    assert seen <= ALLOWED_GUEST_KEYS, seen - ALLOWED_GUEST_KEYS
    body = str(b.get("/api/review-link/round").json())
    for leak in ("Nell lifts", "mock:image", "seed", "lineage", "prompt", "cost", "house/low-angle", "verdict"):
        assert leak not in body, leak
