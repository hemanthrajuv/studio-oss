# SPDX-License-Identifier: AGPL-3.0-or-later
"""The job queue (specs/jobs): success, retries, failure, cancel, lease expiry, pools."""
import pytest
from sqlalchemy import text

from jobhelpers import claim_until, clear_queue, enqueue, events, job_row, states
from studio.db import owner_engine, tenant_session
from studio.jobs import queue
from studio.jobs.worker import Worker


@pytest.fixture(autouse=True)
def _clean(database):
    clear_queue()
    yield
    clear_queue()


@pytest.fixture
def runner():
    return Worker(["llm", "gen"])  # not started: tests drive claim and run by hand


def test_success(person, runner):
    p = person.project()
    job_id = enqueue(person, "demo.echo", {"message": "hi there", "steps": 2, "delay": 0}, p["id"])
    assert job_row(person, job_id).state == "queued"
    runner.run(claim_until("llm", job_id))
    job = job_row(person, job_id)
    assert (job.state, job.attempts, job.result) == ("succeeded", 1, {"echo": "hi there", "steps": 2})
    assert job.started_at and job.finished_at and job.error is None
    ev = events(person, job_id)
    assert states(person, job_id) == ["queued", "running", "succeeded"]
    assert [p["message"] for k, p in ev if k == "progress"] == ["Step 1 of 2", "Step 2 of 2"]
    assert "".join(p["chunk"] for k, p in ev if k == "text").strip() == "hi there"


def test_retry_then_success(person, runner):
    job_id = enqueue(person, "demo.flaky", {"fail_times": 1})
    runner.run(claim_until("llm", job_id))
    job = job_row(person, job_id)
    assert job.state == "queued" and "attempt 1" in job.error
    # waits before the next attempt (checked from the record, not the clock: the test backoff is short)
    [retry] = [p for k, p in events(person, job_id) if k == "state" and p["state"] == "queued" and "error" in p]
    assert retry["retry_in"] == queue.backoff_seconds(1) > 0
    assert job.run_after > job.started_at
    runner.run(claim_until("llm", job_id))
    job = job_row(person, job_id)
    assert (job.state, job.attempts) == ("succeeded", 2)
    assert states(person, job_id) == ["queued", "running", "queued", "running", "succeeded"]


def test_permanent_failure_keeps_last_error(person, runner):
    job_id = enqueue(person, "demo.flaky", {"fail_times": 99}, max_attempts=3)
    for _ in range(3):
        runner.run(claim_until("llm", job_id))
    job = job_row(person, job_id)
    assert (job.state, job.attempts) == ("failed", 3)
    assert job.error == "RuntimeError: flaky failure on attempt 3"
    assert states(person, job_id)[-1] == "failed"
    assert queue.claim("llm") is None


def test_backoff_grows():
    assert queue.backoff_seconds(1) < queue.backoff_seconds(2) < queue.backoff_seconds(3)


def test_cancel_queued_never_runs(person):
    job_id = enqueue(person, "demo.echo", {"steps": 1, "delay": 0})
    with tenant_session(person.company_id) as db:
        from studio.db.models import Job
        assert queue.cancel(db, db.get(Job, job_id))
        assert not queue.cancel(db, db.get(Job, job_id))  # already over
    assert queue.claim("llm") is None
    job = job_row(person, job_id)
    assert job.state == "cancelled" and job.attempts == 0 and job.finished_at


def test_lease_expiry_requeues(person, runner):
    job_id = enqueue(person, "demo.echo", {"steps": 1, "delay": 0})
    dead = claim_until("llm", job_id)  # a worker took it, then died
    with owner_engine().begin() as c:
        c.execute(text("update jobs set lease_until = now() - interval '1 second' where id = :j"), {"j": job_id})
    assert queue.reap() == [(job_id, "queued")]
    assert job_row(person, job_id).state == "queued"
    assert not queue.renew(dead)  # the dead worker can no longer touch it
    alive = claim_until("llm", job_id)
    assert not queue.succeed(dead, {"stale": True})
    runner.run(alive)
    job = job_row(person, job_id)
    assert (job.state, job.attempts, job.result["echo"]) == ("succeeded", 2, "Hello from the job queue")


def test_lease_expiry_on_last_attempt_fails(person):
    job_id = enqueue(person, "demo.echo", {}, max_attempts=1)
    claim_until("llm", job_id)
    with owner_engine().begin() as c:
        c.execute(text("update jobs set lease_until = now() - interval '1 second' where id = :j"), {"j": job_id})
    assert queue.reap() == [(job_id, "failed")]
    assert job_row(person, job_id).error == queue.LEASE_LOST


def test_pools_are_separate(person):
    gen_id = enqueue(person, "demo.sleep", {"seconds": 0})
    llm_id = enqueue(person, "demo.echo", {"steps": 1, "delay": 0})
    assert job_row(person, gen_id).pool == "gen"
    first = queue.claim("llm")
    assert first.id == llm_id  # the older generation job is not in this pool
    assert queue.claim("llm") is None
    assert queue.claim("gen").id == gen_id
    assert queue.claim("render") is None


def test_unknown_kind_is_refused(person):
    with pytest.raises(ValueError, match="no handler"):
        enqueue(person, "nope.kind")
