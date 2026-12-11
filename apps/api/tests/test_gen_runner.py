# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 3.1: generation runs in the gen pool, with the mock provider."""
import threading
import uuid

import pytest
from sqlalchemy import select, text

from jobhelpers import claim_until, clear_queue, events, job_row, wait_for
from studio.db import owner_engine, tenant_session
from studio.db.models import Asset
from studio.generation import runner
from studio.generation.models import GenerationRun
from studio.generation.providers import registry
from studio.generation.providers.contract import GenRequest
from studio.jobs.worker import Worker


@pytest.fixture
def project(person):
    clear_queue()
    registry.reset()
    yield person.project()
    registry.reset()


def _enqueue(person, project, **params) -> uuid.UUID:
    req = GenRequest(model_id="mock:image", operation="image.generate", prompt="a red door", seed=11,
                     width=64, height=64, params=params)
    with tenant_session(person.company_id) as db:
        job = runner.enqueue_run(db, uuid.UUID(person.company_id), uuid.UUID(project["id"]), req,
                                 created_by=uuid.UUID(person.me["user"]["id"]))
        return job.id


def _run_one(job_id):
    claimed = claim_until("gen", job_id)
    Worker(["gen"]).run(claimed)


def _run_row(person, job_id) -> GenerationRun:
    with tenant_session(person.company_id) as db:
        return db.scalar(select(GenerationRun).where(GenerationRun.job_id == job_id))


def test_success_stores_media_and_records_the_run(person, project):
    job_id = _enqueue(person, project, mock_price_usd=0.5)
    _run_one(job_id)
    job = job_row(person, job_id)
    assert job.state == "succeeded", job.error
    run = _run_row(person, job_id)
    assert run.state == "succeeded" and run.provider_id == "mock" and run.model_id == "mock:image"
    assert float(run.cost_usd) == 0.5 and run.charged and float(run.gpu_seconds) > 0 and run.wall_s is not None
    assert run.request["prompt"] == "a red door" and run.created_by == uuid.UUID(person.me["user"]["id"])
    assert len(run.output_media_ids) == 1 and job.result["media_ids"] == [str(run.output_media_ids[0])]
    with tenant_session(person.company_id) as db:
        asset = db.get(Asset, run.output_media_ids[0])
        assert asset.project_id == uuid.UUID(project["id"]) and asset.content_type == "image/png"
        usage = db.execute(text("select cost_usd, gpu_seconds, source, model from usage_events "
                                "where ref_kind = 'generation_run' and ref_id = :r"), {"r": f"{run.id}#1"}).one()
    assert float(usage.cost_usd) == 0.5 and usage.source == "generation" and usage.model == "mock:image"
    assert any(k == "progress" for k, _ in events(person, job_id))
    assert person.client.get(f"/api/assets/{run.output_media_ids[0]}/url").status_code == 200


def test_provider_failure_text_kept_and_retried_when_not_charged(person, project):
    job_id = _enqueue(person, project, mock_fail="CUDA out of memory. Tried to allocate 2.25 GiB")
    _run_one(job_id)
    job = job_row(person, job_id)
    assert job.state == "queued" and job.error == "CUDA out of memory. Tried to allocate 2.25 GiB"
    run = _run_row(person, job_id)
    assert run.state == "failed" and run.error == "CUDA out of memory. Tried to allocate 2.25 GiB"
    assert run.wall_s is not None and not run.charged
    _run_one(job_id)  # the retry reuses the run row
    run = _run_row(person, job_id)
    assert run.attempts == 2


def test_charged_failure_is_not_retried(person, project):
    job_id = _enqueue(person, project, mock_fail="content policy refusal", mock_charged=True, mock_price_usd=0.3)
    _run_one(job_id)
    job = job_row(person, job_id)
    assert job.state == "failed" and job.error == "content policy refusal" and job.attempts == 1
    run = _run_row(person, job_id)
    assert run.charged and float(run.cost_usd) == pytest.approx(0.3)
    with tenant_session(person.company_id) as db:  # the money spent is still on the ledger
        assert db.execute(text("select ok from usage_events where ref_id = :r"), {"r": f"{run.id}#1"}).scalar() is False


def test_cancel_is_forwarded_to_the_provider(person, project, monkeypatch):
    monkeypatch.setattr(runner, "POLL", 0.05)
    cancelled = []
    p = registry.get("mock")
    orig = p.cancel

    async def spy(h, acct):
        cancelled.append(h.id)
        await orig(h, acct)
    monkeypatch.setattr(p, "cancel", spy)
    job_id = _enqueue(person, project, mock_steps=100000)
    claimed = claim_until("gen", job_id)
    t = threading.Thread(target=Worker(["gen"]).run, args=(claimed,))
    t.start()
    wait_for(lambda: _run_row(person, job_id) is not None and _run_row(person, job_id).provider_handle)
    r = person.client.post(f"/api/jobs/{job_id}/cancel")
    assert r.status_code == 200, r.text
    t.join(15)
    assert not t.is_alive() and cancelled
    run = _run_row(person, job_id)
    assert run.state == "cancelled" and job_row(person, job_id).state == "cancelled"


def test_unreachable_comfyui_fails_with_connection_error_and_no_charge(person, project, monkeypatch):
    from studio.generation.providers import netguard
    monkeypatch.setenv(netguard.ENV, "127.0.0.1")
    assert person.client.put("/api/providers/comfyui/account",
                             json={"config": {"base_url": "http://127.0.0.1:9"}}).status_code == 200
    req = GenRequest(model_id="comfyui:qwen-image", operation="image.generate", prompt="x", seed=1)
    with tenant_session(person.company_id) as db:
        job_id = runner.enqueue_run(db, uuid.UUID(person.company_id), uuid.UUID(project["id"]), req,
                                    created_by=None).id
    _run_one(job_id)
    run = _run_row(person, job_id)
    assert run.state == "failed" and "Cannot reach ComfyUI at http://127.0.0.1:9" in run.error
    assert not run.charged and float(run.cost_usd) == 0
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from usage_events where ref_id like :r"),
                         {"r": f"{run.id}%"}).scalar() == 0
