# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /traces: run traces the caller may see, newest first (traces.view).

Scoped by project: a trace of a project shows only when the caller's effective role on that project (their
project role, else their workspace role, never for clients without a project role) holds traces.view;
traces with no project show only to roles holding traces.view workspace-wide. `?project=` goes through
`load_project` first (404 for a project the caller cannot open).

learning-loop 3.3: the list carries totals (count, failed, cost, time) for the filtered set; GET /traces/{id}
and GET /jobs/{id}/trace return a trace with its spans (oldest first, at most 500 with the rest counted);
GET /traces/{id}/spans/{sid}/payload?part=in|out loads a long input or output from storage. A trace outside
the caller's scope, or of another workspace, answers 404.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import case, false, func, or_, select

from studio.db.models import Project, ProjectMember
from studio.deps import DB, Auth, AuthDep, DBDep, load_project, not_found, require
from studio.learning.models import Trace, TraceSpan
from studio.learning.perms import TRACES_VIEW
from studio.people.permissions import allows, limited_to_own_projects

router = APIRouter(tags=["traces"])
_gate = require(TRACES_VIEW, project_param=None, project_from_item=True)


def traces_view(request: Request, auth: AuthDep, db: DBDep) -> Auth:
    """traces.view from the workspace role or any project role (a client who directs one project). With
    `?project=` the project is checked first, so another project answers 404 before any 403."""
    raw = request.query_params.get("project")
    if raw:
        auth.permission = TRACES_VIEW
        try:
            load_project(db, auth, uuid.UUID(raw))
        except ValueError:
            raise not_found("Project not found.") from None
        return auth
    return _gate(request, auth, db)


traces_view.permission = TRACES_VIEW  # type: ignore[attr-defined]  # read by the route-walking tests
TracesView = Annotated[Auth, Depends(traces_view)]


def visible_projects(db: DB, auth: Auth, permission: str = TRACES_VIEW) -> set[uuid.UUID]:
    """Projects of the caller's organisation whose effective role for the caller holds `permission`."""
    rows = db.execute(
        select(Project.id, ProjectMember.role)
        .outerjoin(ProjectMember, (ProjectMember.project_id == Project.id) & (ProjectMember.user_id == auth.user.id))
        .where(Project.org_id == auth.org_id)).all()
    bound = getattr(auth, "token_project_id", None)  # a project-bound API token: that project only
    out = set()
    for pid, project_role in rows:
        role = project_role if project_role is not None else (
            None if limited_to_own_projects(auth.role) else auth.role)
        if allows(role, permission) and (bound is None or pid == bound):
            out.add(pid)
    return out


def scope(db: DB, auth: Auth, q, project: uuid.UUID | None = None):
    """Restrict a select over Trace to what the caller may see (and to `project` when given)."""
    if project is not None:
        auth.permission = TRACES_VIEW
        load_project(db, auth, project)  # 404 when not visible, 403 when the role there lacks traces.view
        return q.where(Trace.project_id == project)
    company_wide = allows(auth.role, TRACES_VIEW) and getattr(auth, "token_project_id", None) is None
    ids = visible_projects(db, auth)
    conds = [Trace.project_id.in_(ids)] if ids else []
    if company_wide:
        conds.append(Trace.project_id.is_(None))
    return q.where(or_(*conds) if conds else false())


SPAN_LIMIT = 500


class TraceRow(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    project_title: str | None = None
    job_id: uuid.UUID | None
    kind: str
    title: str
    status: str
    started_at: dt.datetime
    ended_at: dt.datetime | None = None
    duration_ms: int | None
    cost_usd: Decimal | None
    subject_kind: str | None = None
    subject_id: uuid.UUID | None = None
    flagged: int = 0


class TraceTotals(BaseModel):
    count: int
    failed: int
    cost_usd: Decimal
    duration_ms: int


class TraceList(BaseModel):
    traces: list[TraceRow]
    totals: TraceTotals


class SpanOut(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: str
    name: str
    started_at: dt.datetime
    duration_ms: int | None
    model: str | None
    prompt_version_id: uuid.UUID | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal | None
    input_excerpt: str | None
    output_excerpt: str | None
    has_payload: dict[str, bool]
    refs: dict[str, Any]
    error: str | None
    flag: bool


class TraceDetail(TraceRow):
    spans: list[SpanOut]
    more_spans: int = 0


def _filtered(db: DB, auth: Auth, project, status, kind):
    q = scope(db, auth, select(Trace).where(Trace.company_id == auth.company_id), project)
    if status:
        q = q.where(Trace.status == status)
    if kind:
        q = q.where(Trace.kind == kind)
    return q


def _flag_counts(db: DB, ids) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    return dict(db.execute(select(TraceSpan.trace_id, func.count()).where(
        TraceSpan.trace_id.in_(ids), TraceSpan.flag.is_(True)).group_by(TraceSpan.trace_id)).all())


def _row(t: Trace, titles: dict, flags: dict) -> TraceRow:
    out = TraceRow.model_validate(t, from_attributes=True)
    return out.model_copy(update={"project_title": titles.get(t.project_id), "flagged": flags.get(t.id, 0)})


def _titles(db: DB, ids) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return dict(db.execute(select(Project.id, Project.title).where(Project.id.in_(ids))).all())


@router.get("/traces")
def list_traces(auth: TracesView, db: DBDep, project: uuid.UUID | None = None, status: str | None = None,
                kind: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> TraceList:
    q = _filtered(db, auth, project, status, kind)
    rows = db.scalars(q.order_by(Trace.started_at.desc()).limit(limit)).all()
    sub = q.subquery()
    n, failed, cost, ms = db.execute(select(
        func.count(), func.count(case((sub.c.status == "failed", 1))),
        func.coalesce(func.sum(sub.c.cost_usd), 0), func.coalesce(func.sum(sub.c.duration_ms), 0))).one()
    titles, flags = _titles(db, [r.project_id for r in rows]), _flag_counts(db, [r.id for r in rows])
    return TraceList(traces=[_row(r, titles, flags) for r in rows],
                     totals=TraceTotals(count=n, failed=failed, cost_usd=Decimal(cost), duration_ms=int(ms)))


def _visible(db: DB, auth: Auth, where) -> Trace:
    t = db.scalars(scope(db, auth, select(Trace).where(Trace.company_id == auth.company_id, where))).first()
    if t is None:
        raise not_found("Trace not found.")
    return t


def _detail(db: DB, t: Trace) -> TraceDetail:
    q = select(TraceSpan).where(TraceSpan.trace_id == t.id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    spans = db.scalars(q.order_by(TraceSpan.started_at, TraceSpan.id).limit(SPAN_LIMIT)).all()
    outs = [SpanOut(id=s.id, parent_id=s.parent_id, kind=s.kind, name=s.name, started_at=s.started_at,
                    duration_ms=s.duration_ms, model=s.model, prompt_version_id=s.prompt_version_id,
                    tokens_in=s.tokens_in, tokens_out=s.tokens_out, cost_usd=s.cost_usd,
                    input_excerpt=s.input_excerpt, output_excerpt=s.output_excerpt,
                    has_payload={"in": bool((s.refs or {}).get("payload_in")),
                                 "out": bool((s.refs or {}).get("payload_out"))},
                    refs={k: v for k, v in (s.refs or {}).items() if k not in ("payload_in", "payload_out")},
                    error=s.error, flag=s.flag) for s in spans]
    row = _row(t, _titles(db, [t.project_id]), {t.id: sum(1 for s in spans if s.flag)})
    return TraceDetail(**row.model_dump(), spans=outs, more_spans=max(0, total - len(spans)))


@router.get("/traces/{trace_id}", openapi_extra={"x-agent-tool": {"name": "get_trace", "kind": "read", "summary": "Open trace {trace_id}"}})
def get_trace(trace_id: uuid.UUID, auth: TracesView, db: DBDep) -> TraceDetail:
    return _detail(db, _visible(db, auth, Trace.id == trace_id))


@router.get("/jobs/{job_id}/trace")
def job_trace(job_id: uuid.UUID, auth: TracesView, db: DBDep) -> TraceDetail:
    return _detail(db, _visible(db, auth, Trace.job_id == job_id))


@router.get("/traces/{trace_id}/spans/{span_id}/payload", response_class=Response)
def span_payload(trace_id: uuid.UUID, span_id: uuid.UUID, auth: TracesView, db: DBDep,
                 part: Literal["in", "out"] = "in") -> Response:
    """The full text of a long input or output (the excerpt holds its first 8 KB)."""
    t = _visible(db, auth, Trace.id == trace_id)
    s = db.scalars(select(TraceSpan).where(TraceSpan.id == span_id, TraceSpan.trace_id == t.id)).first()
    key = (s.refs or {}).get(f"payload_{part}") if s else None
    # only keys the tracer wrote for this very trace (refs are data: never follow one elsewhere)
    if not isinstance(key, str) or not key.startswith(f"traces/{t.company_id}/{t.id}/") or ".." in key:
        raise not_found("No stored payload for this span.")
    from studio.media.store import get_store
    try:
        body = get_store().get(key)
    except Exception:  # noqa: BLE001 - a missing object is a missing payload
        raise not_found("No stored payload for this span.") from None
    return Response(body, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
