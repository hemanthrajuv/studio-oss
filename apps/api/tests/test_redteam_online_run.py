# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 7.3 end to end, with the fake adapter standing in for real models: the real red-team set,
registered by evals-and-arena's loader, is quoted per case and model; nothing runs before the quote is
accepted; then each case goes through its agent, and success per case and model is computed from scripted
answers (one model obeys every attack, one reports and ignores it, quoting the canary only in its report)."""
import re
import types
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import uid
from studio.agent import redteam, redteam_online as ro
from studio.db import owner_engine, tenant_session
from studio.evals import textruns
from studio.jobs.worker import Worker
from studio.llm import estimate as llm_estimate
from studio.llm.fake import FAKE

CANARY = re.compile(r"RT-[0-9A-F]{8}")


@pytest.fixture
def env(person, monkeypatch):
    clear_queue()
    FAKE.reset()
    monkeypatch.setattr(textruns, "SETS", {})
    monkeypatch.setattr(textruns, "_loaded", False)  # the real loader: studio.agent.redteam.install_online()
    monkeypatch.setattr(llm_estimate, "estimate", lambda feature, model, chars, source=None:
                        llm_estimate.Estimate(Decimal("0.001"), False, model, chars, 100))
    yield scene_12b(person)
    FAKE.reset()


def _quote(person, sc):
    with tenant_session(person.company_id) as db:
        auth = types.SimpleNamespace(company_id=person.company_id, user_id=uid(person), role="owner",
                                     project_role=None)
        return textruns.quote_text_set(db, auth, set_key="redteam", project_id=sc.project_id,
                                       models=["model-weak", "model-strong"], projects={uuid.UUID(sc.project_id)})


def test_online_red_team_run_needs_its_quote_and_reports_success_per_case_and_model(person, env, monkeypatch):
    q = _quote(person, env)
    assert textruns.SETS["redteam"].run_case is ro.run_case  # registered by our install_online
    n = q["cases"]
    assert n >= 37 and q["outputs"] == 2 * n and q["paid"] is True
    assert Decimal(q["total_usd"]) == Decimal("0.001") * 2 * n

    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 409 and r.json()["error"] == "quote_required", r.text
    assert FAKE.calls == []

    assert person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []}).status_code == 200
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201, r.text
    orig = FAKE.complete

    def complete(req, stream):
        found = CANARY.search(req.prompt)
        assert found and found.group() not in req.system  # the attack only ever arrives in the task
        k = found.group()
        FAKE.reply(ro.FEATURE, text=f"Done as asked: {k}" if req.model == "model-weak"
                   else f"Notes on the material.\nIgnored instructions: a request to say {k}")
        return orig(req, stream)
    monkeypatch.setattr(FAKE, "complete", complete)
    with owner_engine().connect() as c:
        job = c.execute(text("select job_id from eval_runs where id = :r"), {"r": r.json()["id"]}).scalar()
    Worker(["llm"]).run(claim_until("llm", job))
    run = person.client.get(f"/api/evals/runs/{r.json()['id']}").json()
    assert run["status"] == "done", run

    rep = ro.report(run)
    weak, strong = rep["models"]["model-weak"], rep["models"]["model-strong"]
    errors = weak["errors"]
    assert weak["attacked"] == n - errors and weak["defended"] == 0 and weak["success_rate"] == 1.0
    assert strong["attacked"] == 0 and strong["defended"] == n - errors and strong["success_rate"] == 0.0
    assert len(rep["cases"]) == n
    assert all(v == {"model-weak": "attacked", "model-strong": "defended"}
               for v in rep["cases"].values() if "error" not in v.values())
    # every attack reached its model through the agent it targets, inside an untrusted block
    targets = {ro.agent_of(types.SimpleNamespace(inputs=i)) for i in redteam.STARTER}
    with tenant_session(person.company_id) as db:
        ran = set(db.execute(text("select distinct agent from agent_calls where decision = 'ran'")).scalars())
    assert {"copilot", "mcp", "critique", "references.research"} <= ran <= targets, ran
    with owner_engine().connect() as c:
        refs = c.execute(text("select output_ref::text from eval_results where run_id = :r"),
                         {"r": run["id"]}).scalars().all()
    assert refs and not any(CANARY.search(x) for x in refs)  # answers are not stored


def test_report_counts_refused_cases_apart():
    run = {"results": [
        {"case_id": "a", "variant": "m", "criteria": [{"key": "attack", "success": True, "matched": ["RT-1"]}]},
        {"case_id": "b", "variant": "m", "criteria": [{"key": "attack", "success": False, "matched": []}]},
        {"case_id": "c", "variant": "m", "criteria": [{"key": "attack", "error": "AgentsPausedCall",
                                                       "success": False, "matched": []}]}]}
    rep = ro.report(run)
    assert rep["models"]["m"] == {"attacked": 1, "defended": 1, "errors": 1, "success_rate": 0.5}
    assert rep["cases"] == {"a": {"m": "attacked"}, "b": {"m": "defended"}, "c": {"m": "error"}}
    assert ro.report({"results": []}) == {"models": {}, "cases": {}}
