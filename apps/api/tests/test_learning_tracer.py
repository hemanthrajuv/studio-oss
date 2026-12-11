# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 3.1: one run trace per job, spans from steps, the model gateway and generation runs."""
import types
import uuid

import pytest
from sqlalchemy import text

from jobhelpers import claim_until, clear_queue
from studio.db import owner_engine, tenant_session
from studio.jobs import queue, registry
from studio.jobs.worker import Worker
from studio.learning import tracer
from studio.llm import gateway
from studio.llm.fake import FAKE


def _job(company_id, kind, project_id=None):
    with owner_engine().begin() as c:
        jid = c.execute(text(
            "insert into jobs (company_id, project_id, kind, pool, input, state, attempts, max_attempts) "
            "values (:c, :p, :k, 'llm', '{}'::jsonb, 'running', 1, 1) returning id"),
            {"c": company_id, "p": project_id, "k": kind}).scalar()
    return queue.Claimed(id=jid, company_id=uuid.UUID(str(company_id)), project_id=project_id, kind=kind,
                         pool="llm", input={}, attempt=1, max_attempts=1, created_by=None)


def _run_with(monkeypatch, claimed, fn):
    monkeypatch.setattr(registry, "get", lambda kind: types.SimpleNamespace(fn=fn))
    Worker(["llm"]).run(claimed)


def traces(company_id, job_id):
    with owner_engine().connect() as c:
        tr = c.execute(text("select id, status, kind, cost_usd, duration_ms from traces where job_id = :j"),
                       {"j": job_id}).all()
        spans = c.execute(text("select s.kind, s.name, s.error, s.refs, s.input_excerpt, s.model, s.cost_usd, "
                               "s.parent_id, s.payload_asset_id, s.id from trace_spans s join traces t "
                               "on t.id = s.trace_id where t.job_id = :j order by s.started_at"),
                          {"j": job_id}).mappings().all()
    return tr, spans


def test_every_registered_job_kind_yields_one_trace(person, monkeypatch):
    kinds = sorted(registry.load_handlers())
    assert len(kinds) > 10

    def fake(ctx):
        with tracer.span("step", "fake work"):
            return {"ok": True}
    for kind in kinds:
        claimed = _job(person.company_id, kind)
        _run_with(monkeypatch, claimed, fake)
        tr, spans = traces(person.company_id, claimed.id)
        assert len(tr) == 1 and tr[0].status == "done" and tr[0].kind == kind, kind
        assert len(spans) >= 2 and spans[0]["parent_id"] is None, kind
        assert spans[1]["parent_id"] == spans[0]["id"]  # nested under the attempt span


def test_a_failed_step_records_the_error(person, monkeypatch):
    claimed = _job(person.company_id, "demo.write")

    def boom(ctx):
        with tracer.span("step", "render scene"):
            raise ValueError("the scene has no shots")
    _run_with(monkeypatch, claimed, boom)
    tr, spans = traces(person.company_id, claimed.id)
    assert tr[0].status == "failed"
    step = next(s for s in spans if s["name"] == "render scene")
    assert step["error"] == "ValueError: the scene has no shots"


def test_secret_like_keys_and_values_are_redacted(person, monkeypatch):
    claimed = _job(person.company_id, "demo.write")

    def leaky(ctx):
        with tracer.span("step", "call") as sp:
            sp.set(refs={"api_key": "abc123secretvalue", "shot": "1A"})
            sp.excerpt(input="Authorization: Bearer sk-ant-api03-" + "x" * 40)
    _run_with(monkeypatch, claimed, leaky)
    _, spans = traces(person.company_id, claimed.id)
    step = next(s for s in spans if s["name"] == "call")
    assert step["refs"]["api_key"].startswith("[REDACTED") and step["refs"]["shot"] == "1A"
    assert "sk-ant-api03" not in step["input_excerpt"]


def test_model_calls_add_llm_spans_and_long_text_goes_to_a_payload(person, monkeypatch):
    FAKE.reset()
    project = person.project()
    claimed = _job(person.company_id, "demo.write", project_id=uuid.UUID(project["id"]))
    long_prompt = "A lighthouse at dawn. " * 600  # > 8 KB
    vid = uuid.uuid4()

    def calls(ctx):
        gateway.complete(feature="demo.write", system="s", prompt=long_prompt, model="claude-opus-5-5",
                         company_id=person.company_id, agent="demo", prompt_version_id=vid)
        return {}
    _run_with(monkeypatch, claimed, calls)
    _, spans = traces(person.company_id, claimed.id)
    llm = next(s for s in spans if s["kind"] == "llm")
    assert llm["name"] == "demo.write" and llm["model"] and llm["parent_id"] == spans[0]["id"]
    assert len(llm["input_excerpt"].encode()) <= 8 * 1024 + 3 and llm["refs"]["payload_in"]
    assert llm["payload_asset_id"] is not None
    from studio.media.store import get_store
    assert get_store().get(llm["refs"]["payload_in"]).decode() == long_prompt
    with owner_engine().connect() as c:
        pv = c.execute(text("select prompt_version_id from trace_spans where id = :i"), {"i": llm["id"]}).scalar()
    assert pv == vid
    FAKE.reset()


def test_outside_a_job_nothing_is_recorded(person):
    with tenant_session(person.company_id) as db:
        before = db.execute(text("select count(*) from trace_spans")).scalar()
    with tracer.span("step", "no trace") as sp:
        sp.set(refs={"x": 1})
    gateway.complete(feature="demo.write", system="s", prompt="p", model="claude-opus-5-5",
                     company_id=person.company_id, agent="demo")
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from trace_spans")).scalar() == before


def test_generation_run_adds_a_generation_span(person):
    from studio.generation import runner
    from studio.generation.providers import registry as providers
    from studio.generation.providers.contract import GenRequest
    clear_queue()
    providers.reset()
    project = person.project()
    req = GenRequest(model_id="mock:image", operation="image.generate", prompt="a red door", seed=11,
                     width=64, height=64)
    with tenant_session(person.company_id) as db:
        job = runner.enqueue_run(db, uuid.UUID(person.company_id), uuid.UUID(project["id"]), req,
                                 created_by=uuid.UUID(person.me["user"]["id"]))
    Worker(["gen"]).run(claim_until("gen", job.id))
    tr, spans = traces(person.company_id, job.id)
    assert tr[0].status == "done" and tr[0].kind == "gen.run"
    gen = next(s for s in spans if s["kind"] == "generation")
    assert gen["model"] == "mock:image" and gen["refs"]["run_id"] and gen["refs"]["media_ids"]
    providers.reset()


def test_kinds_are_checked():
    with pytest.raises(ValueError):
        with tracer.span("dance", "x"):
            pass
