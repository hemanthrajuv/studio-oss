# SPDX-License-Identifier: AGPL-3.0-or-later
"""The worker process runs queued jobs (specs/jobs)."""
import subprocess
import sys
import time

import pytest

from jobhelpers import clear_queue, enqueue, job_row, states, wait_for
from studio.jobs.worker import Worker


@pytest.fixture(autouse=True)
def _clean(database):
    clear_queue()
    yield
    clear_queue()


def done(person, job_id, state="succeeded"):
    return lambda: job_row(person, job_id).state == state


def test_in_process_worker_completes_queued_job(person):
    job_id = enqueue(person, "demo.echo", {"steps": 2, "delay": 0})  # queued before any worker runs
    with Worker(["llm"], poll=0.05):
        wait_for(done(person, job_id))
    assert states(person, job_id) == ["queued", "running", "succeeded"]


def test_busy_generation_pool_does_not_block_llm(person):
    slow = enqueue(person, "demo.sleep", {"seconds": 30})
    with Worker(["gen", "llm"], poll=0.05):
        wait_for(lambda: job_row(person, slow).state == "running")
        fast = enqueue(person, "demo.echo", {"steps": 1, "delay": 0})
        wait_for(done(person, fast), timeout=5)
        assert job_row(person, slow).state == "running"
        from studio.db import tenant_session
        from studio.db.models import Job
        from studio.jobs import queue
        with tenant_session(person.company_id) as db:
            queue.cancel(db, db.get(Job, slow))


def test_cancel_running_job_stops_handler(person):
    from studio.db import tenant_session
    from studio.db.models import Job
    from studio.jobs import queue
    job_id = enqueue(person, "demo.sleep", {"seconds": 30})
    w = Worker(["gen"], poll=0.05).start()
    try:
        wait_for(lambda: job_row(person, job_id).state == "running")
        with tenant_session(person.company_id) as db:
            assert queue.cancel(db, db.get(Job, job_id))
        started = time.monotonic()
    finally:
        w.stop(timeout=15)
    assert time.monotonic() - started < 8  # the handler noticed and stopped, not after 30 s
    assert not any(t.is_alive() for t in w.threads)
    job = job_row(person, job_id)
    assert job.state == "cancelled" and job.result is None
    assert states(person, job_id)[-1] == "cancelled"


def test_worker_retries_until_success(person):
    job_id = enqueue(person, "demo.flaky", {"fail_times": 2})
    with Worker(["llm"], poll=0.05):
        wait_for(done(person, job_id))
    assert job_row(person, job_id).attempts == 3


def test_worker_command_runs_a_job(person):
    job_id = enqueue(person, "demo.echo", {"steps": 1, "delay": 0})
    proc = subprocess.Popen([sys.executable, "-m", "studio.worker", "--pools", "llm"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        wait_for(done(person, job_id), timeout=20)
    finally:
        proc.terminate()
        out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 0, out
    assert "worker started: pools=llm" in out


def test_unknown_pool_is_refused():
    with pytest.raises(ValueError, match="unknown pools"):
        Worker(["video"])
