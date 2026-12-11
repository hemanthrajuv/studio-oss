# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job routes: start an API-startable job, read it, cancel it, and stream its events (SSE)."""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sse_starlette.sse import EventSourceResponse

from studio.config import get_settings
from studio.db import set_company
from studio.db.models import Job
from studio.deps import Auth, DBDep, load_project, not_found, require, user_companies
from studio.jobs import queue, registry
from studio.projects import activity
from studio.schemas import JobCreate, JobOut

router = APIRouter(tags=["jobs"])

JobRead = Annotated[Auth, Depends(require("projects.view"))]
JobWrite = Annotated[Auth, Depends(require("generation.run", project_from_item=True))]
POLL_SECONDS = 2.0  # fallback when a notification is missed


def load_job(db, auth: Auth, job_id: uuid.UUID) -> Job:
    """A job the person may see (a member of its project's organisation, or its creator when it
    has no project). 404 otherwise."""
    for company_id in [auth.company_id] + [c for c in user_companies(db, auth.user.id) if c != auth.company_id]:
        if company_id is None:
            continue
        set_company(db, company_id)
        job = db.get(Job, job_id)
        if job is None:
            continue
        if job.project_id is not None:
            load_project(db, auth, job.project_id)
        elif job.created_by != auth.user.id:
            break
        return job
    raise not_found("Job not found.")


@router.post("/projects/{project_id}/jobs", status_code=status.HTTP_201_CREATED, response_model=JobOut)
@activity.not_logged("starting a job changes no project content; the feature a job serves logs its result")
def start_job(project_id: uuid.UUID, body: JobCreate, auth: JobWrite, db: DBDep) -> Job:
    """Start a job of a kind that may be started from the API (e.g. demo.echo)."""
    project = load_project(db, auth, project_id)
    h = registry.get(body.kind)
    if h is None or not h.api:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Jobs of kind {body.kind!r} can't be started here.")
    data = body.input
    if h.input_model is not None:
        try:
            data = h.input_model(**body.input).model_dump(mode="json")
        except ValidationError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Invalid job input: " + "; ".join(
                                    f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from None
    return queue.enqueue(db, project.company_id, body.kind, data, project_id=project.id, created_by=auth.user.id)


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, auth: JobRead, db: DBDep) -> Job:
    return load_job(db, auth, job_id)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut, responses={409: {"description": "Already finished"}})
def cancel_job(job_id: uuid.UUID, auth: JobWrite, db: DBDep) -> Job:
    """Cancel a queued or running job. A queued job never runs; a running one is told to stop."""
    job = load_job(db, auth, job_id)
    if not queue.cancel(db, job):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This job has already {job.state}.")
    return job


def _conninfo() -> str:
    return make_url(get_settings().app_url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _events(request: Request, job_id: uuid.UUID, company_id: uuid.UUID, after: int):
    """Replay events after `after`, then follow new ones until the job reaches a final state.

    Waits on LISTEN job_<id> (the insert trigger notifies), and polls every 2 s in case a
    notification is missed. Runs as the app role with the job's company set."""
    channel = "job_" + job_id.hex
    async with await psycopg.AsyncConnection.connect(_conninfo(), autocommit=True) as conn:
        await conn.execute(f'listen "{channel}"')
        last = after
        while True:
            async with conn.transaction():
                await conn.execute("select set_config('app.company_id', %s, true)", [str(company_id)])
                cur = await conn.execute("select state from jobs where id = %s", [job_id])
                state_row = await cur.fetchone()
                cur = await conn.execute(
                    "select id, kind, at, payload from job_events where job_id = %s and id > %s order by id",
                    [job_id, last])
                rows = await cur.fetchall()
            for event_id, kind, at, payload in rows:
                last = event_id
                yield {"id": str(event_id), "event": kind,
                       "data": json.dumps(payload, separators=(",", ":"), default=str)}
            if state_row is None or state_row[0] in queue.TERMINAL:
                return
            if await request.is_disconnected():
                return
            try:
                async for _ in conn.notifies(timeout=POLL_SECONDS, stop_after=1):
                    pass
            except asyncio.CancelledError:
                raise


@router.get("/jobs/{job_id}/events", response_class=EventSourceResponse,
            responses={200: {"content": {"text/event-stream": {}},
                             "description": "Server-sent events: id, event (progress | state | text), "
                                            "data (JSON). Closes after the final state."}})
def job_events(job_id: uuid.UUID, request: Request, auth: JobRead, db: DBDep,
               last_event_id: Annotated[str | None, Header()] = None,
               after: Annotated[int | None, Query(description="Replay events after this id.")] = None):
    """The job's progress, text and state changes as they happen."""
    job = load_job(db, auth, job_id)
    start = after if after is not None else (int(last_event_id) if (last_event_id or "").isdigit() else 0)
    return EventSourceResponse(_events(request, job.id, job.company_id, start), ping=15,
                               headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})
