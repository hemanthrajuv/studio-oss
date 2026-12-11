# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Postgres job queue.

States: queued -> running -> succeeded | failed | cancelled (a failed attempt with retries left goes
back to queued with a later run_after). Every state change writes a `state` job event in the same
transaction, so the event log and the job row always agree.

Roles: enqueue, events, completion and cancel run as the app role with the job's company set.
Only the claim and the reaper, which look across tenants by design, run as the owner role.
A running job's attempt number is its fencing token: a worker whose lease was reaped and handed to
another worker can no longer change the job.
"""
from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session as DB

from studio.config import get_settings
from studio.db import owner_engine, tenant_session
from studio.db.models import Job, JobEvent
from studio.jobs import registry

TERMINAL = {"succeeded", "failed", "cancelled"}
LEASE_LOST = "The worker running this job stopped (its lease expired)."


@dataclasses.dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    company_id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    pool: str
    input: dict[str, Any]
    attempt: int
    max_attempts: int
    created_by: uuid.UUID | None


def add_event(db: DB, company_id, job_id, kind: str, payload: dict) -> None:
    from studio import secrets
    db.add(JobEvent(company_id=company_id, job_id=job_id, kind=kind, payload=secrets.redact(payload)))


def enqueue(db: DB, company_id: uuid.UUID, kind: str, input: dict | None = None, *,
            project_id: uuid.UUID | None = None, created_by: uuid.UUID | None = None,
            max_attempts: int | None = None) -> Job:
    """Queue a job (in the caller's transaction, which must have `company_id` set)."""
    h = registry.get(kind)
    if h is None:
        raise ValueError(f"no handler for job kind {kind!r}")
    from studio.agent import guard
    guard.check_enqueue(company_id, kind, user_id=created_by, project_id=project_id)  # 409 while paused
    from studio.telemetry import jobs as job_telemetry
    input = job_telemetry.inject(input)  # the worker's span joins the trace of whoever queued it
    job = Job(company_id=company_id, project_id=project_id, kind=kind, pool=h.pool, input=input,
              max_attempts=max_attempts or h.max_attempts, created_by=created_by)
    db.add(job)
    db.flush()
    add_event(db, company_id, job.id, "state", {"state": "queued"})
    db.flush()
    db.refresh(job)
    return job


def claim(pool: str) -> Claimed | None:
    """Take the oldest runnable job of a pool, skipping jobs other workers hold. Owner role."""
    lease = get_settings().job_lease_seconds
    with owner_engine().begin() as c:
        row = c.execute(text("""
            update jobs set state = 'running', attempts = attempts + 1,
                   lease_until = now() + make_interval(secs => :lease),
                   started_at = coalesce(started_at, now()), updated_at = now()
            where id = (select id from jobs
                        where pool = :pool and state = 'queued' and run_after <= now()
                        order by created_at for update skip locked limit 1)
            returning id, company_id, project_id, kind, pool, input, attempts, max_attempts, created_by
        """), {"pool": pool, "lease": lease}).mappings().first()
        if row is None:
            return None
        c.execute(text("insert into job_events (company_id, job_id, kind, payload) "
                       "values (:c, :j, 'state', jsonb_build_object('state', 'running', 'attempt', :n))"),
                  {"c": row["company_id"], "j": row["id"], "n": row["attempts"]})
    return Claimed(row["id"], row["company_id"], row["project_id"], row["kind"], row["pool"],
                   row["input"] or {}, row["attempts"], row["max_attempts"], row["created_by"])


def _fenced(db: DB, job: Claimed, sql: str, params: dict) -> bool:
    return db.execute(text(sql + " where id = :id and state = 'running' and attempts = :n"),
                      {"id": job.id, "n": job.attempt, **params}).rowcount == 1


def renew(job: Claimed) -> bool:
    """Extend the lease. False when the job is no longer this worker's (cancelled or reaped)."""
    with tenant_session(job.company_id) as db:
        return _fenced(db, job, "update jobs set lease_until = now() + make_interval(secs => :lease)",
                       {"lease": get_settings().job_lease_seconds})


def is_current(job: Claimed) -> bool:
    with tenant_session(job.company_id) as db:
        return db.execute(text("select 1 from jobs where id = :id and state = 'running' and attempts = :n"),
                          {"id": job.id, "n": job.attempt}).first() is not None


def emit(job: Claimed, kind: str, payload: dict) -> None:
    with tenant_session(job.company_id) as db:
        add_event(db, job.company_id, job.id, kind, payload)


def succeed(job: Claimed, result: Any) -> bool:
    with tenant_session(job.company_id) as db:
        stmt = text("update jobs set state = 'succeeded', result = :result, error = null, "
                    "lease_until = null, finished_at = now(), updated_at = now()"
                    " where id = :id and state = 'running' and attempts = :n").bindparams(
            bindparam("result", type_=JSONB))
        result = _with_warnings(db, job, result)
        ok = db.execute(stmt, {"id": job.id, "n": job.attempt, "result": result}).rowcount == 1
        if ok:
            add_event(db, job.company_id, job.id, "state", {"state": "succeeded", "result": result})
        return ok


def _with_warnings(db: DB, job: Claimed, result: Any) -> Any:
    """Warnings the job's model calls raised (e.g. ignored instructions in untrusted text) join a dict
    result as `warnings`, so the job result shows them (agent-security)."""
    if not isinstance(result, dict) or "warnings" in result:
        return result
    rows = db.execute(text("select payload from job_events where job_id = :j and kind = 'warning' order by at"),
                      {"j": job.id}).scalars().all()
    return {**result, "warnings": list(rows)} if rows else result


def backoff_seconds(attempt: int) -> float:
    return get_settings().job_backoff_base * (2 ** attempt)


def fail(job: Claimed, error: str, retry: bool = True) -> str | None:
    """Record a failed attempt: back to queued after a backoff, or failed when out of attempts (or when
    `retry` is false: a refusal such as paused agents or a secret in the prompt is final).
    Returns the new state, or None when the job was no longer this worker's."""
    from studio import secrets
    error = secrets.redact_text(error)[:2000]
    with tenant_session(job.company_id) as db:
        if retry and job.attempt < job.max_attempts:
            delay = backoff_seconds(job.attempt)
            if _fenced(db, job, "update jobs set state = 'queued', error = :e, lease_until = null, "
                                "run_after = now() + make_interval(secs => :d), updated_at = now()",
                       {"e": error, "d": delay}):
                add_event(db, job.company_id, job.id, "state",
                          {"state": "queued", "error": error, "retry_in": delay, "attempt": job.attempt})
                return "queued"
            return None
        if _fenced(db, job, "update jobs set state = 'failed', error = :e, lease_until = null, "
                            "finished_at = now(), updated_at = now()", {"e": error}):
            add_event(db, job.company_id, job.id, "state", {"state": "failed", "error": error})
            return "failed"
        return None


def cancel(db: DB, job: Job) -> bool:
    """Cancel a queued or running job (caller's transaction, company set). False if already over."""
    done = db.execute(text("update jobs set state = 'cancelled', lease_until = null, finished_at = now(), "
                           "updated_at = now() where id = :id and state in ('queued', 'running')"),
                      {"id": job.id}).rowcount == 1
    if done:
        add_event(db, job.company_id, job.id, "state", {"state": "cancelled"})
        db.flush()
    db.refresh(job)
    return done


def reap() -> list[tuple[uuid.UUID, str]]:
    """Requeue running jobs whose lease expired (their worker died); fail them when out of attempts.
    Owner role: it looks across tenants."""
    with owner_engine().begin() as c:
        rows = c.execute(text("""
            with expired as (
                select id from jobs where state = 'running' and lease_until < now()
                for update skip locked)
            update jobs j set
                state = case when j.attempts >= j.max_attempts then 'failed' else 'queued' end,
                error = :e, lease_until = null, run_after = now(), updated_at = now(),
                finished_at = case when j.attempts >= j.max_attempts then now() end
            from expired where j.id = expired.id
            returning j.id, j.company_id, j.state
        """), {"e": LEASE_LOST}).all()
        for job_id, company_id, state in rows:
            c.execute(text("insert into job_events (company_id, job_id, kind, payload) values "
                           "(:c, :j, 'state', jsonb_build_object('state', cast(:s as text), 'error', cast(:e as text)))"),
                      {"c": company_id, "j": job_id, "s": state, "e": LEASE_LOST})
    return [(r[0], r[2]) for r in rows]
