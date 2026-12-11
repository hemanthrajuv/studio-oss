# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 8.1 (API side): "Claude makes a film".

An MCP client with a scoped token creates a project from an idea, drafts the premise and the script, lists the
shots, quotes and approves a keyframe on the mock provider, and rejects a take with a reason. The fake adapter
writes; workers run the jobs. Checks: each step is in the activity log "via MCP (<name>)", every spend went
through approve_quote, and the jobs have traces. The person ticks the gate checklist in the app (a human step),
and the breakdown that makes shots is seeded (it is not an agent tool)."""
from sqlalchemy import text

import mcphelpers as mcp
from genshothelpers import pass_gate_d, scene_12b, set_models
from jobhelpers import clear_queue, job_row, wait_for
from projecthelpers import stage
from studio.db import owner_engine
from studio.generation import presets
from studio.generation.providers import registry
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from test_script import DRAFT
from tokenhelpers import issue

NAME = "Claude laptop"
LABEL = f"(via MCP ({NAME}))"


def ok(result, *codes):
    err, out = result
    assert not err and out["status"] in (codes or (200, 201, 202)), out
    return out["body"]


def finish(person, job_id, pool):
    with Worker([pool], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"), timeout=30)
    row = job_row(person, job_id)
    assert row.state == "succeeded", row.error
    return row


def tick_checklist(person, pid, kind):
    gate = stage(person, pid, kind)
    for i in range(len(gate["checklist"])):
        r = person.client.put(f"/api/projects/{pid}/stages/{gate['id']}/checks/{i}", json={"checked": True})
        assert r.status_code == 200, r.text


def seed_take(person, pid, shot_id, keyframe_id) -> str:
    with owner_engine().begin() as c:
        pair = c.execute(text("insert into take_pairs (company_id, project_id, shot_id, keyframe_id, pair_type) "
                              "values (:c, :p, :s, :k, 'take_whole') returning id"),
                         {"c": person.company_id, "p": pid, "s": shot_id, "k": keyframe_id}).scalar()
        return str(c.execute(text(
            "insert into takes (company_id, project_id, shot_id, pair_id, slot, keyframe_id, model_id, provider_id, "
            "seed, state, fps, duration_s) values (:c, :p, :s, :pair, 'A', :k, 'mock:video', 'mock', 10, 'ready', "
            "24, 5) returning id"),
            {"c": person.company_id, "p": pid, "s": shot_id, "pair": pair, "k": keyframe_id}).scalar())


def test_claude_makes_a_film(person):
    clear_queue()
    FAKE.reset()
    FAKE.reply("writing.script_draft", text=DRAFT)
    registry.reset()
    presets.sync()
    try:
        made = issue(person, scopes=("read", "write", "generate", "review"), name=NAME)
        v, token_id = made["value"], made["token"]["id"]

        # an idea becomes a project and a premise
        pid = ok(mcp.call(v, "create_project", {"title": "The Twelfth Tag"}), 201)["id"]
        ok(mcp.call(v, "start_writing", {"project_id": pid, "entry": "idea", "brief": "",
                                         "text": "A miner's wife counts the brass tags as the men come up."}))
        job = ok(mcp.call(v, "draft_premise", {"project_id": pid}), 202)
        premise_job = finish(person, job["id"], "llm")
        premises = ok(mcp.call(v, "list_versions", {"project_id": pid, "kind": "premise"}))
        premise_id = (premises["versions"] if isinstance(premises, dict) else premises)[-1]["id"]

        # the person ticks Gate A's checklist in the app; Claude approves the premise and passes the gate
        tick_checklist(person, pid, "premise")
        ok(mcp.call(v, "approve_version", {"project_id": pid, "vid": premise_id, "pass_gate": True}))

        # the script
        job = ok(mcp.call(v, "draft_script", {"project_id": pid}), 202)
        script_job = finish(person, job["id"], "llm")
        scripts = ok(mcp.call(v, "list_versions", {"project_id": pid, "kind": "script"}))
        assert (scripts["versions"] if isinstance(scripts, dict) else scripts)

        # shots (the breakdown is seeded), then a keyframe: quote, yes, run on the mock provider
        sc = scene_12b(person, pid)
        pass_gate_d(person, pid)
        set_models(person, draft_params={"mock_price_usd": 0.25})
        shots = ok(mcp.call(v, "list_shots", {"project_id": pid}))
        listed = shots["shots"] if isinstance(shots, dict) else shots
        assert sc.shot_id in [s["id"] for s in listed]
        quoted = ok(mcp.call(v, "generate_keyframes", {"shot_id": sc.shot_id, "count": 1}), 201)
        assert quoted["started"] is False
        qid = quoted["quote"]["id"]
        accepted = ok(mcp.call(v, "approve_quote", {"quote_id": qid}))
        with owner_engine().connect() as c:
            gen_jobs = [str(r.id) for r in c.execute(text("select id from jobs where input->>'quote_id' = :q"),
                                                     {"q": qid})]
        assert gen_jobs, accepted
        gen_rows = [finish(person, j, "gen") for j in gen_jobs]
        frames = ok(mcp.call(v, "list_keyframes", {"shot_id": sc.shot_id}))
        kf_list = frames["keyframes"] if isinstance(frames, dict) else frames
        kid = next(k["id"] for k in kf_list if k.get("state") == "ready")

        # a take comes back and Claude rejects it with a reason
        take_id = seed_take(person, pid, sc.shot_id, kid)
        reason = ok(mcp.call(v, "review_reasons", {}))[0]["code"]
        ok(mcp.call(v, "review_verdict", {"kind": "take", "subject_id": take_id, "verdict": "rejected",
                                          "reason": reason, "note": "Her eyes leave the lamp."}), 201)

        # every step is in the activity log via MCP
        items = person.client.get(f"/api/projects/{pid}/activity", params={"limit": 200}).json()["items"]
        by_token = [e for e in items if e["via"] == "token"]
        assert by_token and all(LABEL in e["summary"] for e in by_token), by_token
        assert len(by_token) >= 5, [e["summary"] for e in items]
        # every spend went through approve_quote with this token
        with owner_engine().connect() as c:
            spends = c.execute(text("select count(*) from agent_calls where token_id = :t and tool = 'approve_quote' "
                                    "and decision = 'ran' and status_code < 300"), {"t": token_id}).scalar()
            accepted_quotes = c.execute(text("select count(*) from quotes where project_id = :p and state in "
                                             "('accepted', 'used')"), {"p": pid}).scalar()
            traced = c.execute(text("select count(*) from traces where job_id = any(cast(:j as uuid[]))"),
                               {"j": [str(premise_job.id), str(script_job.id)] + [str(r.id) for r in gen_rows]}).scalar()
            calls = c.execute(text("select count(*) from agent_calls where token_id = :t"), {"t": token_id}).scalar()
        assert spends == accepted_quotes == 1
        assert traced == 2 + len(gen_rows)
        assert calls >= 12
    finally:
        registry.reset()
        FAKE.reset()
        clear_queue()
