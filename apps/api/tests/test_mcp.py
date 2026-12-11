# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 6.1: the MCP server at /api/mcp, driven by the MCP client SDK against the test app.

Every tool call is the token owner's API call (dispatcher), so roles, scopes, gates and quotes apply as in the
app; errors carry the API's status and body."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import mcphelpers as mcp
from genquotehelpers import jobs_of_quote
from genshothelpers import pass_gate_d, scene_12b, set_models
from jobhelpers import clear_queue
from peoplehelpers import new_member
from reviewhelpers import keyframe as review_keyframe
from reviewhelpers import shot as review_shot
from studio.agent import catalogue
from studio.db import owner_engine
from studio.generation import presets
from studio.generation.providers import registry
from tokenhelpers import issue
from videotakehelpers import gate, keyframe, set_shot, set_video_models

ALL = ("read", "write", "generate", "review")


def anon() -> TestClient:
    from studio.main import app
    return TestClient(app)


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
ACCEPT = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_no_token_is_401():
    r = anon().post("/api/mcp", json=INIT, headers=ACCEPT)
    assert r.status_code == 401 and r.headers.get("www-authenticate") == "Bearer"
    r = anon().post("/api/mcp", json=INIT, headers={**ACCEPT, "Authorization": "Bearer stu_" + "x" * 43})
    assert r.status_code == 401


def test_revoked_token_is_401_and_cookie_with_token_is_400(person):
    made = issue(person)
    assert mcp.tools(made["value"])
    r = person.client.post("/api/mcp", json=INIT, headers={**ACCEPT, "Authorization": f"Bearer {made['value']}"})
    assert r.status_code == 400  # a browser session cookie and a token together
    person.client.post(f"/api/tokens/{made['token']['id']}/revoke")
    r = anon().post("/api/mcp", json=INIT, headers={**ACCEPT, "Authorization": f"Bearer {made['value']}"})
    assert r.status_code == 401


def test_list_tools_follows_the_scopes_with_annotations(person):
    ro = mcp.tools(issue(person, scopes=("read",))["value"])
    assert ro and all(t.annotations.read_only_hint for t in ro.values())
    assert set(ro) == {n for n, t in catalogue.tools().items() if t.kind == "read"}
    rw = mcp.tools(issue(person, scopes=("read", "write"))["value"])
    assert "create_project" in rw and "approve_quote" not in rw
    assert rw["create_project"].annotations.read_only_hint is False
    full = mcp.tools(issue(person, scopes=ALL)["value"])
    assert "approve_quote" in full and set(full) == set(catalogue.tools())
    t = full["move_task"]
    assert t.input_schema["type"] == "object" and "task_id" in t.input_schema["required"]
    assert t.description


def test_create_project_through_claude(person):
    err, out = mcp.call(issue(person, name="Claude laptop")["value"], "create_project", {"title": "By Claude"})
    assert not err and out["status"] == 201, out
    pid = out["body"]["id"]
    items = person.client.get(f"/api/projects/{pid}/activity").json()["items"]
    assert any("(via MCP (Claude laptop))" in e["summary"] for e in items), items
    with owner_engine().connect() as c:
        row = c.execute(text("select agent, via, decision, status_code from agent_calls where tool = 'create_project' "
                             "and token_id is not null order by at desc limit 1")).one()
    assert tuple(row) == ("mcp", "mcp", "ran", 201)


def test_artist_token_approve_is_forbidden(person):
    artist = new_member(person, "artist", "Ari")
    pid = person.project("Review")["id"]
    kid = review_keyframe(person, pid, review_shot(person, pid))
    direct = artist.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "approved"})
    err, out = mcp.call(issue(artist, scopes=ALL)["value"], "review_verdict",
                        {"kind": "keyframe", "subject_id": kid, "verdict": "approved"})
    assert err and out["status"] == direct.status_code == 403
    assert out["body"] == direct.json() and out["body"]["permission"]


def test_project_bound_token_gets_404_elsewhere(person):
    a, b = person.project("A"), person.project("B")
    v = issue(person, project_id=a["id"])["value"]
    assert mcp.call(v, "get_project", {"project_id": a["id"]})[1]["status"] == 200
    err, out = mcp.call(v, "get_project", {"project_id": b["id"]})
    assert err and out["status"] == 404


@pytest.fixture
def shot(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_models(person, draft_params={"mock_price_usd": 0.25}, final_params={"mock_price_usd": 0.5})
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    registry.reset()


def test_generate_returns_a_quote_without_running(person, shot):
    err, out = mcp.call(issue(person, scopes=ALL)["value"], "generate_keyframes",
                        {"shot_id": shot.shot_id, "count": 2})
    assert not err and out["status"] == 201, out
    q = out["body"]["quote"]
    assert out["body"]["started"] is False and q["total_usd"] == 0.5 and q["needs_yes"]
    assert jobs_of_quote(person, q["id"]) == []


def test_approve_needs_the_generate_scope(person, shot):
    v = issue(person, scopes=("read", "write"))["value"]
    err, out = mcp.call(v, "generate_keyframes", {"shot_id": shot.shot_id, "count": 1})
    assert err and out["body"]["error"] == "missing_scope" and out["body"]["scope"] == "generate"  # REST layer
    err, out = mcp.call(issue(person, scopes=ALL)["value"], "generate_keyframes", {"shot_id": shot.shot_id, "count": 1})
    assert not err, out
    qid = out["body"]["quote"]["id"]
    err, out = mcp.call(v, "approve_quote", {"quote_id": qid})
    assert err and out["status"] == 403
    assert out["body"]["error"] == "refused_policy" and out["body"]["scope"] == "generate"
    assert jobs_of_quote(person, qid) == []


def test_approve_with_generate_starts_the_mock_job(person, shot):
    v = issue(person, scopes=ALL)["value"]
    [(e1, quoted), (e2, accepted)] = mcp.calls(v, [
        ("generate_keyframes", {"shot_id": shot.shot_id, "count": 1}),
        ("approve_quote", lambda prior: {"quote_id": prior[0][1]["body"]["quote"]["id"]}),
    ])
    assert not e1 and not e2, (quoted, accepted)
    qid = quoted["body"]["quote"]["id"]
    assert accepted["status"] in (200, 201) and jobs_of_quote(person, qid)
    with owner_engine().connect() as c:
        row = c.execute(text("select decision, status_code from agent_calls where tool = 'approve_quote' "
                             "and args->>'amount_usd' is not null order by at desc limit 1")).one()
    assert row.decision == "ran" and row.status_code == accepted["status"]


def test_gate_blocked_comes_back_with_the_approver(person, shot):
    gate(person, shot.project_id, True)
    set_shot(person, shot.shot_id, motion_prompt="Nell raises the lamp", pair_type="cut_inside", seconds=4)
    keyframe(person, shot.project_id, shot.shot_id)
    direct = person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={})
    err, out = mcp.call(issue(person, scopes=ALL)["value"], "animate_shot", {"shot_id": shot.shot_id})
    assert err and out["status"] == 409 == direct.status_code
    assert out["body"] == direct.json() and out["body"]["error"] == "gate_blocked"


def test_unknown_tool_is_an_error(person):
    err, out = mcp.call(issue(person)["value"], "drop_tables", {})
    assert err and out["status"] == 404
