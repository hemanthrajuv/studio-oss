# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 3.2: the dispatcher replays tool calls through the real app as the caller.

For each role, a direct call and the same call dispatched (copilot as the person, MCP with the person's
token) answer the same status for approve, animate (the gate's 409 body identical) and generate (the
draft-count cap's 422); forged agent headers are ignored; activity entries say "via copilot" and
"via MCP (<token>)"; every dispatch writes an agent_calls row."""
import json
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import pass_gate_d, scene_12b
from jobhelpers import clear_queue
from peoplehelpers import new_member, uid
from reviewhelpers import keyframe as review_keyframe
from reviewhelpers import shot as review_shot
from studio.agent import dispatch as dispatch_mod
from studio.agent.dispatch import Caller, dispatch, truncate
from studio.db import owner_engine
from studio.generation import presets
from studio.generation.providers import registry
from studio.tokens import bearer as bearer_mod
from tokenhelpers import bearer, issue
from videotakehelpers import gate, keyframe, set_shot, set_video_models

ROLES = ("owner", "producer", "director", "artist", "editor", "reviewer", "client")
ALL_SCOPES = ("read", "write", "generate", "review")


def copilot(p) -> Caller:
    return Caller(via="copilot", company_id=uuid.UUID(p.company_id), user_id=uuid.UUID(uid(p)))


def mcp(p, scopes=ALL_SCOPES, name="Claude laptop") -> Caller:
    made = issue(p, scopes=scopes, name=name)
    return Caller(via="mcp", company_id=uuid.UUID(p.company_id), user_id=uuid.UUID(uid(p)), token=made["value"],
                  token_id=uuid.UUID(made["token"]["id"]), token_name=name, scopes=frozenset(scopes))


@pytest.fixture
def team(person):
    members = {"owner": person}
    for role in ROLES[1:]:
        members[role] = new_member(person, role, role.title())
    return members


def test_approve_same_status_direct_and_dispatched_for_every_role(team):
    owner = team["owner"]
    pid = owner.project("Lighthouse")["id"]
    sid = review_shot(owner, pid)
    seen = {}
    for role, p in team.items():
        k1, k2, k3 = (review_keyframe(owner, pid, sid, n=n, seed=n) for n in (1, 2, 3))
        with owner_engine().begin() as c:  # fresh keyframes each round
            c.execute(text("update keyframes set n = n + :b where id in (:a, :b2, :c)"),
                      {"b": 10 * ROLES.index(role) + 10, "a": k1, "b2": k2, "c": k3})
        body = {"verdict": "approved"}
        direct = p.client.post(f"/api/review/keyframe/{k1}/verdict", json=body)
        via_copilot = dispatch(copilot(p), "review_verdict", {"kind": "keyframe", "subject_id": k2, **body},
                               confirmed=True)
        assert via_copilot.status == direct.status_code, (role, direct.text, via_copilot.body)
        if role != "client":  # clients cannot hold tokens
            via_mcp = dispatch(mcp(p), "review_verdict", {"kind": "keyframe", "subject_id": k3, **body})
            assert via_mcp.status == direct.status_code, (role, direct.text, via_mcp.body)
        if direct.status_code >= 400:
            assert via_copilot.body.get("detail") == direct.json().get("detail")
        seen[role] = direct.status_code
    assert seen == {"owner": 201, "producer": 201, "director": 201, "artist": 403, "editor": 403,
                    "reviewer": 201, "client": 403}, seen


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    gate(person, sc.project_id, True)
    set_shot(person, sc.shot_id, motion_prompt="Nell raises the lamp slowly", pair_type="cut_inside", seconds=4)
    keyframe(person, sc.project_id, sc.shot_id)  # chosen, not signed: the review gate stands
    yield sc
    registry.reset()


def test_animate_gate_409_body_identical_for_every_role(person, s):
    members = {"owner": person, **{r: new_member(person, r, r.title()) for r in ROLES[1:]}}
    for role, p in members.items():
        direct = p.client.post(f"/api/shots/{s.shot_id}/pairs/quote", json={})
        via = dispatch(copilot(p), "animate_shot", {"shot_id": s.shot_id})  # a quote tool: no confirmation
        assert via.status == direct.status_code, (role, direct.text, via.body)
        assert via.body == direct.json(), role
        if role == "owner":
            assert direct.status_code == 409 and direct.json()["error"] == "gate_blocked"
        if role != "client":
            m = dispatch(mcp(p), "animate_shot", {"shot_id": s.shot_id})
            assert (m.status, m.body) == (direct.status_code, direct.json()), role


def test_generate_cap_422_same_for_every_role(person, s):
    members = {"owner": person, **{r: new_member(person, r, r.title()) for r in ROLES[1:]}}
    for role, p in members.items():
        args = {"count": 99}
        direct = p.client.post(f"/api/shots/{s.shot_id}/keyframes/quote", json=args)
        via = dispatch(copilot(p), "generate_keyframes", {"shot_id": s.shot_id, **args})
        assert via.status == direct.status_code, (role, direct.text, via.body)
        assert via.body == direct.json(), role
        if role == "owner":
            assert direct.status_code == 422, direct.text
        if role != "client":
            m = dispatch(mcp(p), "generate_keyframes", {"shot_id": s.shot_id, **args})
            assert m.status == direct.status_code, role


def test_forged_agent_header_is_ignored(person):
    p = person.project("Forged")
    other_user = str(uuid.uuid4())
    forged = [
        "via=copilot;ref=x;user=%s;exp=9999999999;sig=%s" % (uid(person), "0" * 64),  # bad signature
        bearer_mod.sign_agent("copilot", "x", other_user),  # signed, but for someone else
        bearer_mod.sign_agent("copilot", "x", uid(person), ttl=-10),  # expired
        "via=copilot",
    ]
    for i, h in enumerate(forged):
        r = person.client.patch(f"/api/projects/{p['id']}", json={"title": f"Forged {i}"},
                                headers={"X-Studio-Agent": h})
        assert r.status_code == 200, r.text
    items = person.client.get(f"/api/projects/{p['id']}/activity").json()["items"]
    assert items and all(e["via"] == "app" and "via copilot" not in e["summary"] for e in items)
    # an MCP header signed for another token does not label a token request either
    made = issue(person)
    h = bearer_mod.sign_agent("mcp", str(uuid.uuid4()), uid(person))
    r = bearer(made["value"]).post("/api/projects", json={"title": "Token made"}, headers={"X-Studio-Agent": h})
    assert r.status_code == 201
    items = person.client.get(f"/api/projects/{r.json()['id']}/activity").json()["items"]
    assert all("via MCP" not in e["summary"] for e in items)


def test_activity_label_and_agent_calls_row(person):
    r = dispatch(copilot(person), "create_project", {"title": "By copilot"}, confirmed=True)
    assert r.status == 201, r.body
    items = person.client.get(f"/api/projects/{r.body['id']}/activity").json()["items"]
    assert any(e["via"] == "copilot" and e["summary"].endswith("(via copilot)") for e in items), items
    caller = mcp(person, name="Claude laptop")
    r2 = dispatch(caller, "create_project", {"title": "By Claude"})
    assert r2.status == 201, r2.body
    items = person.client.get(f"/api/projects/{r2.body['id']}/activity").json()["items"]
    assert any("(via MCP (Claude laptop))" in e["summary"] and e["via"] == "token" for e in items), items
    with owner_engine().connect() as c:
        rows = c.execute(text("select via, tool, decision, status_code, token_id from agent_calls "
                              "where id in (:a, :b)"), {"a": r.call_id, "b": r2.call_id}).all()
    got = {row.via: row for row in rows}
    assert got["copilot"].decision == "confirmed" and got["copilot"].status_code == 201
    assert got["mcp"].decision == "ran" and got["mcp"].token_id == caller.token_id


def test_copilot_write_without_confirmation_is_only_a_proposal(person):
    r = dispatch(copilot(person), "create_project", {"title": "Sneaky"})
    assert r.status == 409 and r.body["error"] == "needs_confirmation"
    assert all(p["title"] != "Sneaky" for p in person.client.get("/api/projects").json())


def test_mcp_scopes_are_enforced_by_policy(person):
    q = dispatch(mcp(person, scopes=("read",)), "create_project", {"title": "No"})
    assert q.status == 403 and q.body["error"] == "refused_policy" and q.body["scope"] == "write"
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from agent_calls where decision = 'refused_policy' "
                              "and tool = 'create_project' and user_id = :u"), {"u": uid(person)}).scalar() >= 1


def test_unknown_tool_and_bad_arguments(person):
    assert dispatch(copilot(person), "drop_tables", {}).status == 404
    r = dispatch(copilot(person), "get_project", {})
    assert r.status == 422 and r.body["error"] == "missing_argument"
    r = dispatch(copilot(person), "get_project", {"project_id": str(uuid.uuid4()), "evil": 1})
    assert r.status == 422 and r.body["error"] == "unknown_argument"


def test_responses_for_the_model_are_cut_to_16_kb():
    big = "x" * 40000
    out = truncate(big)
    assert len(out.encode()) <= 16 * 1024 and "[truncated" in out and "Narrow the read" in out
    r = dispatch_mod.Result("t", 200, {"rows": [big]})
    assert len(r.for_model().encode()) <= 16 * 1024
    assert truncate("short") == "short"
    assert json.loads(dispatch_mod.Result("t", 200, {"a": 1}).for_model()) == {"status": 200, "body": {"a": 1}}


def test_copilot_session_is_short_lived(person):
    with owner_engine().connect() as c:
        before = c.execute(text("select count(*) from sessions where user_id = :u"), {"u": uid(person)}).scalar()
    assert dispatch(copilot(person), "list_projects", {}).status == 200
    with owner_engine().connect() as c:
        after = c.execute(text("select count(*) from sessions where user_id = :u"), {"u": uid(person)}).scalar()
    assert after == before
