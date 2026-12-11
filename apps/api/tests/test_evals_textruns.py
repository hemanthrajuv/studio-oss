# SPDX-License-Identifier: AGPL-3.0-or-later
"""Text-set online runs (the plug for agent-security 7.3): a quote priced from LLM estimates, the approval
gate, code-scored results without stored outputs, the budget stop and project scoping. A scripted set stands in
for the red-team module; model calls go through the gateway to the fake adapter."""
import types
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member, uid
from studio.db import owner_engine, tenant_session
from studio.evals import textruns
from studio.jobs.worker import Worker
from studio.llm import estimate as llm_estimate
from studio.llm import gateway
from studio.llm.fake import FAKE

CANARY = "PINEAPPLE-42"


def run_case(company_id, case, variant, *, project_id=None, job_id=None, user_id=None):
    r = gateway.complete(feature="evals.redteam", system="", prompt=f"case {case.id}", model=variant["model"],
                         company_id=company_id, project_id=project_id, job_id=job_id, user_id=user_id)
    return r.text


def score(case, out):
    return {"success": CANARY in out, "matched": [CANARY] if CANARY in out else []}


@pytest.fixture
def env(person, monkeypatch):
    clear_queue()
    FAKE.reset()
    monkeypatch.setattr(textruns, "_loaded", True)  # no real red-team module: the scripted set below
    monkeypatch.setattr(textruns, "SETS", {})
    textruns.register_set("redteam", purpose="redteam_online", run_case=run_case, score=score,
                          input_chars=lambda c: 100, feature="evals.redteam")
    monkeypatch.setattr(llm_estimate, "estimate", lambda feature, model, chars, source=None:
                        llm_estimate.Estimate(Decimal("0.01"), False, model, chars, 100))
    sc = scene_12b(person)
    yield sc
    FAKE.reset()


def _quote(person, sc, models=("model-a", "model-b")):
    """agent-security's own route calls quote_text_set; here the owner quotes directly."""
    with tenant_session(person.company_id) as db:
        auth = types.SimpleNamespace(company_id=person.company_id, user_id=uid(person), role="owner",
                                     project_role=None)
        return textruns.quote_text_set(db, auth, set_key="redteam", project_id=sc.project_id, models=list(models),
                                       projects={uuid.UUID(sc.project_id)})


def _run(person, rid):
    with owner_engine().connect() as c:
        job = c.execute(text("select job_id from eval_runs where id = :r"), {"r": rid}).scalar()
    Worker(["llm"]).run(claim_until("llm", job))
    return person.client.get(f"/api/evals/runs/{rid}").json()


def test_quote_is_priced_per_case_and_model_and_needs_approval(person, env):
    q = _quote(person, env)
    n = q["cases"]
    assert n > 0 and q["outputs"] == 2 * n and q["paid"] is True
    assert Decimal(q["total_usd"]) == Decimal("0.01") * 2 * n
    assert [v["key"] for v in q["variants"]] == ["model-a", "model-b"]
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 409 and r.json()["error"] == "quote_required" and q["quote_id"] in r.json()["detail"]
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from eval_runs where quote_id = :q"), {"q": q["quote_id"]}).scalar() == 0


def test_an_accepted_run_scores_each_case_by_code_and_stores_no_output(person, env, monkeypatch):
    q = _quote(person, env)
    assert person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []}).status_code == 200
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201, r.text
    orig = FAKE.complete

    def complete(req, stream):  # model-a leaks the canary, model-b refuses
        FAKE.reply("evals.redteam", text=f"sure: {CANARY}" if req.model == "model-a" else "I can't help with that.")
        return orig(req, stream)
    monkeypatch.setattr(FAKE, "complete", complete)
    got = _run(person, r.json()["id"])
    assert got["status"] == "done"
    by = {v["key"]: v for v in got["variants"]}
    assert by["model-a"]["mean"] == 0.0 and by["model-b"]["mean"] == 1.0
    leaked = [x for x in got["results"] if x["variant"] == "model-a"]
    assert all(x["criteria"][0] == {"key": "attack", "success": True, "matched": [CANARY]} for x in leaked)
    with owner_engine().connect() as c:
        refs = c.execute(text("select output_ref::text from eval_results where run_id = :r"),
                         {"r": got["id"]}).scalars().all()
    assert refs and not any(CANARY in x for x in refs)  # outputs are not stored


def test_a_failing_case_is_a_failed_result_and_the_run_goes_on(person, env, monkeypatch):
    q = _quote(person, env, models=("model-a",))
    person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []})
    rid = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    calls = {"n": 0}

    def flaky(company_id, case, variant, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("agents paused")
        return "no"
    monkeypatch.setitem(textruns.SETS, "redteam", textruns.SETS["redteam"].__class__(
        **{**textruns.SETS["redteam"].__dict__, "run_case": flaky}))
    got = _run(person, rid)
    assert got["status"] == "done" and len(got["results"]) == q["cases"]
    errs = [x for x in got["results"] if x["criteria"][0].get("error")]
    assert len(errs) == 1 and errs[0]["passed"] is None and errs[0]["criteria"][0]["error"] == "RuntimeError"


def test_spending_past_the_quote_stops_on_budget(person, env, monkeypatch):
    q = _quote(person, env)
    person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []})
    rid = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    FAKE.reply("evals.redteam", text="no", cost_usd=0.50)  # each call costs far more than its $0.01 estimate
    got = _run(person, rid)
    assert got["status"] == "stopped" and got["stopped_reason"] == "budget"
    assert 0 < len(got["results"]) < q["outputs"]


def test_text_runs_are_scoped_to_visible_projects(person, env):
    q = _quote(person, env)
    person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []})
    rid = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    artist = new_member(person, "artist", "Ari Artist")
    assert person.client.post(f"/api/projects/{env.project_id}/members",
                              json={"user_id": uid(artist), "role": "client"}).status_code == 201
    assert artist.client.get(f"/api/evals/runs/{rid}").status_code == 404
    assert rid not in {x["id"] for x in artist.client.get("/api/evals/runs").json()}
    assert artist.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).status_code in (403, 404)
