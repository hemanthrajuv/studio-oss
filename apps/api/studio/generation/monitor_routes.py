# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job monitor routes.

GET  /projects/{pid}/jobs?state=&kind=&limit=    content.edit   the project's jobs, newest first
GET  /projects/{pid}/jobs/events                  content.edit   SSE: every job event of the project
POST /projects/{pid}/jobs/{jid}/cancel            generation.run starter (or jobs.manage) cancels queued/running
POST /projects/{pid}/jobs/{jid}/retry             generation.run starter (or jobs.manage) retries failed/cancelled
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from studio.db.models import Job
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import monitor, perms
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.jobs.routes import _conninfo
from studio.projects import activity

router = APIRouter(tags=["job monitor"])

Maker = Annotated[Auth, Depends(require("content.edit"))]
Run = Annotated[Auth, Depends(require(perms.GENERATION_RUN))]
POLL_SECONDS = 1.0


class Starter(BaseModel):
    id: uuid.UUID
    name: str | None


class JobRow(BaseModel):
    id: uuid.UUID
    kind: str
    state: str
    error: str | None = Field(description="The last error exactly as the worker or provider reported it.")
    attempts: int
    max_attempts: int
    created_by: Starter | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    progress: dict[str, Any] | None
    target: dict[str, Any]
    quote_id: uuid.UUID | None
    run_id: uuid.UUID | None
    cost_usd: float | None
    charged: bool | None
    outputs: list[str]
    retry_of: uuid.UUID | None
    model_id: str | None
    can_cancel: bool
    can_retry: bool


class RetryOut(BaseModel):
    job: JobRow | None = Field(None, description="The new job, for jobs that are not paid generation.")
    quote: QuoteOut | None = Field(None, description="The new quote, for a generation run; free ones start at once.")
    started: bool


def _job(db, auth: Auth, project_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    project = load_project(db, auth, project_id)
    job = db.get(Job, job_id)
    if job is None or job.project_id != project.id:
        raise not_found("Job not found.")
    return job


def _row(db, auth: Auth, project_id: uuid.UUID, job_id: uuid.UUID) -> JobRow:
    found = [r for r in monitor.rows(db, auth, project_id, limit=1000) if r["id"] == job_id]
    return JobRow(**found[0])


@router.get("/projects/{project_id}/jobs")
def list_jobs(project_id: uuid.UUID, auth: Maker, db: DBDep,
              state: Literal["queued", "running", "succeeded", "failed", "cancelled"] | None = None,
              kind: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[JobRow]:
    project = load_project(db, auth, project_id)
    return [JobRow(**r) for r in monitor.rows(db, auth, project.id, state=state, kind=kind, limit=limit)]


async def project_events(request: Request, project_id: uuid.UUID, company_id: uuid.UUID, after: int | None):
    """Every job event of the project after `after` (from now when None), until the client goes away.
    Each event's data carries the job id and the job's state at that moment."""
    async with await psycopg.AsyncConnection.connect(_conninfo(), autocommit=True) as conn:
        last = after
        opened = False
        while True:
            async with conn.transaction():
                await conn.execute("select set_config('app.company_id', %s, true)", [str(company_id)])
                if last is None:
                    cur = await conn.execute("select coalesce(max(e.id), 0) from job_events e join jobs j "
                                             "on j.id = e.job_id where j.project_id = %s", [project_id])
                    last = (await cur.fetchone())[0]
                    rows = []
                else:
                    cur = await conn.execute(
                        "select e.id, e.kind, e.at, e.payload, j.id, j.kind, j.state from job_events e "
                        "join jobs j on j.id = e.job_id where j.project_id = %s and e.id > %s "
                        "order by e.id limit 500", [project_id, last])
                    rows = await cur.fetchall()
            if not opened:  # at once, so a client (or a buffering proxy) knows the stream is live
                opened = True
                yield {"event": "ready", "retry": 3000, "data": json.dumps({"after": last})}
            for event_id, kind, at, payload, job_id, job_kind, job_state in rows:
                last = event_id
                yield {"id": str(event_id), "event": kind,
                       "data": json.dumps({"job_id": str(job_id), "job_kind": job_kind, "job_state": job_state,
                                           "at": at, **(payload or {})}, separators=(",", ":"), default=str)}
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_SECONDS)


@router.get("/projects/{project_id}/jobs/events", response_class=EventSourceResponse,
            responses={200: {"content": {"text/event-stream": {}},
                             "description": "Server-sent events for every job of the project: first `ready` "
                                            "(data {after}), then id, event (state | progress | text), data "
                                            "(JSON with job_id, job_state)."}})
def job_monitor_events(project_id: uuid.UUID, request: Request, auth: Maker, db: DBDep,
                       last_event_id: Annotated[str | None, Header()] = None,
                       after: Annotated[int | None, Query(description="Replay events after this id.")] = None):
    project = load_project(db, auth, project_id)
    start = after if after is not None else (int(last_event_id) if (last_event_id or "").isdigit() else None)
    return EventSourceResponse(project_events(request, project.id, project.company_id, start), ping=15,
                               headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


@router.post("/projects/{project_id}/jobs/{job_id}/cancel")
@activity.logged
def cancel_job(project_id: uuid.UUID, job_id: uuid.UUID, auth: Run, db: DBDep) -> JobRow:
    job = _job(db, auth, project_id, job_id)
    monitor.cancel(db, auth, job)
    activity.record(db, auth, project_id, "cancelled", "job", job.id, f"{auth.user.name} cancelled a {job.kind} job",
                    {"kind": job.kind})
    return _row(db, auth, project_id, job.id)


@router.post("/projects/{project_id}/jobs/{job_id}/retry", status_code=201)
@activity.logged
def retry_job(project_id: uuid.UUID, job_id: uuid.UUID, auth: Run, db: DBDep, via: str = "app") -> RetryOut:
    job = _job(db, auth, project_id, job_id)
    out = monitor.retry(db, auth, job, via=via_of(auth, via))
    activity.record(db, auth, project_id, "retried", "job", job.id, f"{auth.user.name} retried a {job.kind} job",
                    {"kind": job.kind, **({"quote_id": str(out["quote"].id)} if "quote" in out else {}),
                     **({"job_id": str(out["job"].id)} if "job" in out else {})})
    if "job" in out:
        return RetryOut(job=_row(db, auth, project_id, out["job"].id), started=True)
    q = out["quote"]
    return RetryOut(quote=quote_out(db, auth, q), started=q.state == "accepted")
