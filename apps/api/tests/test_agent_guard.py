# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 6.2 and 6.3: rate and spend limits, and the kill switch."""
import threading
import uuid
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from jobhelpers import clear_queue, enqueue, job_row, wait_for
from studio.agent import audit, guard
from studio.agent.gate import AgentsPausedCall
from studio.db import owner_engine, tenant_session
from studio.jobs.registry import handler
from studio.jobs.worker import Worker
from studio.llm import gateway
from studio.llm.fake import FAKE


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(guard.ENV, raising=False)
    guard.invalidate()
    FAKE.reset()
    yield
    guard.invalidate()
    FAKE.reset()


def token_actor(person, token=None):
    return guard.Actor(company_id=person.company_id, user_id=person.me["user"]["id"], via="mcp",
                       token_id=token or uuid.uuid4())


def calls(person, **where):
    sql = "select agent, decision, reason, status_code, token_id from agent_calls"
    if where:
        sql += " where " + " and ".join(f"{k} = :{k}" for k in where)
    with tenant_session(person.company_id) as db:
        return [dict(r._mapping) for r in db.execute(text(sql + " order by at"), where)]


# --- 6.2 limits ------------------------------------------------------------------------------------

def test_61st_token_call_in_a_minute_is_rate_limited(person):
    actor = token_actor(person)
    for _ in range(60):
        guard.check(actor, "mcp", "projects.list", "read")
        audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="ran", tool="projects.list",
                     token_id=actor.token_id)
    with pytest.raises(guard.RateLimited) as e:
        guard.check(actor, "mcp", "projects.list", "read")
    assert e.value.status_code == 429 and e.value.error == "rate_limited"
    assert 1 <= e.value.retry_after <= 60 and e.value.response_headers() == {"Retry-After": str(e.value.retry_after)}
    assert e.value.extra["limit"] == 60
    [refused] = calls(person, decision="rate_limited")
    assert refused["token_id"] == actor.token_id and refused["status_code"] == 429
    # another token of the same workspace is not affected
    guard.check(token_actor(person), "mcp", "projects.list", "read")


def test_refusals_render_with_retry_after():
    app = FastAPI()
    guard.install(app)

    @app.get("/flood")
    def flood():
        raise guard.RateLimited(60, 17, "token")

    r = TestClient(app).get("/flood")
    assert r.status_code == 429 and r.headers["Retry-After"] == "17"
    assert r.json()["error"] == "rate_limited" and r.json()["retry_after"] == 17


def test_a_workspace_row_overrides_the_default(person):
    actor = token_actor(person)
    with tenant_session(person.company_id) as db:
        db.execute(text("insert into agent_limits (company_id, scope, ref, calls_per_minute) values (:c, 'token', :t, 2)"),
                   {"c": person.company_id, "t": str(actor.token_id)})
    for _ in range(2):
        guard.check(actor, "mcp", "x", "read")
        audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="ran", token_id=actor.token_id)
    with pytest.raises(guard.RateLimited) as e:
        guard.check(actor, "mcp", "x", "read")
    assert e.value.extra["limit"] == 2


def _approved(person, actor, amount):
    audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="ran", tool="approve_quote",
                 args={"quote_id": str(uuid.uuid4()), "amount_usd": amount}, token_id=actor.token_id)


def test_spend_over_the_daily_limit_is_refused_naming_limit_used_and_asked(person):
    actor = token_actor(person)
    with tenant_session(person.company_id) as db:
        db.execute(text("insert into agent_limits (company_id, scope, ref, spend_usd_per_day) "
                        "values (:c, 'token', :t, 20)"), {"c": person.company_id, "t": str(actor.token_id)})
    _approved(person, actor, 10)
    _approved(person, actor, 8)
    with pytest.raises(guard.SpendLimited) as e:
        guard.check(actor, "mcp", "approve_quote", "spend", quote=Decimal("5"))
    assert e.value.status_code == 409 and e.value.error == "spend_limited"
    assert (e.value.extra["limit"], e.value.extra["used"], e.value.extra["asked"]) == (20.0, 18.0, 5.0)
    assert "20.00" in e.value.detail and "18.00" in e.value.detail and "5.00" in e.value.detail
    [row] = calls(person, decision="spend_limited")
    assert row["reason"] == "limit 20.0000 USD, used 18 USD, asked 5 USD"
    guard.check(actor, "mcp", "approve_quote", "spend", quote={"total_usd": "2"})  # 18 + 2 fits


def test_defaults_per_scope(person):
    assert guard.DEFAULTS == {"token": (60, Decimal("25")), "copilot_user": (30, Decimal("25")),
                              "agent": (120, None)}
    copilot = guard.Actor(company_id=person.company_id, user_id=person.me["user"]["id"], via="copilot")
    assert guard.scope_of(copilot, "copilot") == ("copilot_user", person.me["user"]["id"])
    for _ in range(30):
        audit.record(company_id=person.company_id, agent="copilot", via="copilot", decision="ran",
                     user_id=copilot.user_id)
    with pytest.raises(guard.RateLimited) as e:
        guard.check(copilot, "copilot", "projects.list", "read")
    assert e.value.extra["limit"] == 30
    _approved_copilot = dict(company_id=person.company_id, agent="copilot", via="copilot", decision="confirmed",
                             tool="approve_quote", user_id=copilot.user_id)
    audit.record(**_approved_copilot, args={"amount_usd": 24})
    with pytest.raises((guard.SpendLimited, guard.RateLimited)):
        guard.check(copilot, "copilot", "approve_quote", "spend", quote=2)
    job = guard.Actor(company_id=person.company_id, via="job")
    assert guard.scope_of(job, "critique") == ("agent", "critique")


# --- 6.3 kill switch -------------------------------------------------------------------------------

def test_instance_switch_by_environment(person, monkeypatch):
    monkeypatch.setenv(guard.ENV, "1")
    with pytest.raises(AgentsPausedCall, match="agents_paused"):
        gateway.complete(feature="writing.critique", system="s", prompt="p", model="m", company_id=person.company_id)
    assert FAKE.calls == []
    monkeypatch.setenv(guard.ENV, "research,mcp")
    gateway.complete(feature="writing.critique", system="s", prompt="p", model="m", company_id=person.company_id)
    with pytest.raises(AgentsPausedCall):
        gateway.complete(feature="references.research", system="s", prompt="p", model="m",
                         company_id=person.company_id)
    assert guard.paused_by(person.company_id, "mcp") == "instance"
    assert guard.paused_by(person.company_id, "copilot") is None
    assert [r["decision"] for r in calls(person, decision="paused")] == ["paused", "paused"]


RESEARCH = "test.agentsec.research"
_between = threading.Event()
_resume = threading.Event()


@handler(RESEARCH, pool="llm", max_attempts=3)
def _research_job(ctx):
    ctx.llm("references.research", "Research.", "first query", "m")
    _between.set()
    assert _resume.wait(10)
    ctx.llm("references.research", "Research.", "second query", "m")
    return {"done": True}


def test_pausing_all_stops_a_running_job_refuses_enqueue_and_leaves_other_work(person):
    from test_tasks import task
    clear_queue()
    _between.clear()
    _resume.clear()
    project = person.project()
    job_id = enqueue(person, RESEARCH, {}, project_id=project["id"])
    with Worker(["llm"], poll=0.05):
        assert _between.wait(10)
        r = person.client.put("/api/agents/switches/*", json={"paused": True, "note": "incident"})
        assert r.status_code == 200 and r.json()["paused"] is True
        _resume.set()
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"))
    row = job_row(person, job_id)
    assert row.state == "failed" and row.attempts == 1 and "agents_paused" in row.error
    assert len(FAKE.calls) == 1  # stopped before its next model call

    # enqueueing an agent job is refused with 409
    from test_critique import start_writing
    vid = start_writing(person, project)
    r = person.client.post(f"/api/projects/{project['id']}/versions/{vid}/critique", json={})
    assert r.status_code == 409 and r.json()["error"] == "agents_paused", r.text

    # work that uses no agent keeps going: a board move
    a, b = task(person, project), task(person, project)
    r = person.client.post(f"/api/tasks/{b['id']}/move", json={"stage_id": a["stage_id"], "before_id": a["id"]})
    assert r.status_code == 200, r.text
    with tenant_session(person.company_id) as db:
        decisions = db.execute(text("select decision, tool from agent_calls where decision = 'paused' "
                                    "order by at")).all()
    assert [d.tool for d in decisions] == ["agents.switch", None, None]  # the switch, the job's call, the enqueue

    # resume: agents run again
    assert person.client.put("/api/agents/switches/*", json={"paused": False}).status_code == 200
    gateway.complete(feature="writing.critique", system="s", prompt="p", model="m", company_id=person.company_id)
    clear_queue()


def test_switch_rows_are_cached_briefly_and_invalidated_on_change(person):
    assert guard.paused_by(person.company_id, "critique") is None
    with owner_engine().begin() as c:  # a change that bypasses the endpoint waits for the cache
        c.execute(text("insert into agent_switches (company_id, agent, paused) values (:c, 'writing', true)"),
                  {"c": person.company_id})
    assert guard.paused_by(person.company_id, "critique") is None
    guard.invalidate(person.company_id)
    assert guard.paused_by(person.company_id, "critique") == "workspace"
    assert guard.paused_by(person.company_id, "copilot") is None
