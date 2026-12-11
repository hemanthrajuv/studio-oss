# SPDX-License-Identifier: AGPL-3.0-or-later
import time
import uuid

from sqlalchemy import text

from studio.db import owner_engine, tenant_session
from studio.db.models import Job, JobEvent
from studio.jobs import queue


def clear_queue():
    """Cancel leftovers from other tests so claims see only this test's jobs."""
    with owner_engine().begin() as c:
        c.execute(text("update jobs set state = 'cancelled' where state in ('queued', 'running')"))


def enqueue(person, kind, input=None, project_id=None, **kw):
    with tenant_session(person.company_id) as db:
        job = queue.enqueue(db, uuid.UUID(person.company_id), kind, input or {},
                            project_id=uuid.UUID(project_id) if project_id else None, **kw)
        return job.id


def job_row(person, job_id) -> Job:
    with tenant_session(person.company_id) as db:
        return db.get(Job, job_id)


def events(person, job_id) -> list[tuple[str, dict]]:
    with tenant_session(person.company_id) as db:
        rows = db.query(JobEvent).filter(JobEvent.job_id == job_id).order_by(JobEvent.id).all()
        return [(e.kind, e.payload) for e in rows]


def states(person, job_id) -> list[str]:
    return [p["state"] for k, p in events(person, job_id) if k == "state"]


def wait_for(predicate, timeout=10.0, every=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(every)
    raise AssertionError("timed out waiting")


def claim_until(pool, job_id, timeout=5.0):
    """Claim from a pool until this job comes up (waits out its backoff)."""
    def attempt():
        c = queue.claim(pool)
        assert c is None or c.id == job_id, f"claimed someone else's job {c}"
        return c
    return wait_for(attempt, timeout)
