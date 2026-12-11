# SPDX-License-Identifier: AGPL-3.0-or-later
"""Online evals routes (evals-and-arena 3.2-3.3): drift monitors (variant runs go through learning-loop's
POST /evals/quote and /evals/runs, which delegate to studio.evals.online). Every row that shows a run,
its results or a monitor is limited to projects where the caller holds learning.view (visible_projects)."""
from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.evals import monitors
from studio.learning import evals
from studio.learning.perms import EVALS_MANAGE, LEARNING_VIEW

router = APIRouter(tags=["evals"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]
EvalsManage = Annotated[Auth, Depends(require(EVALS_MANAGE, project_param=None))]


def refused(e: evals.Refused) -> JSONResponse:
    return JSONResponse({"detail": e.message, "error": e.code}, status_code=e.status)


def visible(db, auth) -> set[uuid.UUID]:
    from studio.learning.trace_routes import visible_projects
    return visible_projects(db, auth, LEARNING_VIEW)


def _project(db, auth, project_id: str):
    try:
        p = load_project(db, auth, uuid.UUID(project_id))
    except ValueError:
        raise not_found("Project not found.") from None
    if p.id not in visible(db, auth):
        raise not_found("Project not found.")
    return p


# --- monitors -----------------------------------------------------------------------------------------------

class MonitorQuoteIn(BaseModel):
    prompt_key: str = Field(max_length=200)
    eval_set: str = Field(max_length=200)
    project_id: str
    model: str = Field(max_length=200)
    cadence: str = Field(pattern="^(daily|weekly)$")
    rubric_version_id: str | None = None


class MonitorIn(MonitorQuoteIn):
    monthly_budget_usd: float
    approve: bool = False
    tolerance: float = 0.02


class MonitorPatch(BaseModel):
    status: str | None = Field(default=None, pattern="^(paused|active)$")
    monthly_budget_usd: float | None = None


def _may_spend(auth) -> JSONResponse | None:
    """generation.run at least; the exact right a run's quote needs (generation.spend when paid) is checked
    against the person's role on the monitor's project by monitors.create and monitors.update."""
    from studio.generation import perms as gperms
    from studio.people.permissions import allows
    if not allows(auth.project_role or auth.role, gperms.GENERATION_RUN):
        return refused(evals.Refused("forbidden", f"Monitors need {gperms.GENERATION_RUN}.", 403))
    return None


@router.post("/evals/monitors/quote", status_code=201)
def monitor_quote(body: MonitorQuoteIn, auth: EvalsManage, db: DBDep):
    if (r := _may_spend(auth)) is not None:
        return r
    p = _project(db, auth, body.project_id)
    try:
        return monitors.quote_preview(db, auth, prompt_key=body.prompt_key, set_ref=body.eval_set, project_id=p.id,
                                      model=body.model, cadence=body.cadence,
                                      rubric_version_id=body.rubric_version_id)
    except evals.Refused as e:
        return refused(e)


@router.post("/evals/monitors", status_code=201)
def monitor_create(body: MonitorIn, auth: EvalsManage, db: DBDep):
    if (r := _may_spend(auth)) is not None:
        return r
    p = _project(db, auth, body.project_id)
    try:
        return monitors.create(db, auth, prompt_key=body.prompt_key, set_ref=body.eval_set, project_id=p.id,
                               model=body.model, cadence=body.cadence, monthly_budget_usd=body.monthly_budget_usd,
                               approve=body.approve, rubric_version_id=body.rubric_version_id,
                               tolerance=body.tolerance)
    except evals.Refused as e:
        return refused(e)


@router.get("/evals/monitors")
def monitor_list(auth: LearningView, db: DBDep, prompt_key: str | None = None) -> list[dict[str, Any]]:
    return monitors.list_monitors(db, visible(db, auth), prompt_key)


def _monitor(db, auth, monitor_id: str) -> dict[str, Any]:
    try:
        out = monitors.out(db, uuid.UUID(monitor_id))
    except ValueError:
        out = None
    if out is None or uuid.UUID(out["project_id"]) not in visible(db, auth):
        raise not_found("Monitor not found.")
    return out


@router.get("/evals/monitors/{monitor_id}")
def monitor_get(monitor_id: str, auth: LearningView, db: DBDep):
    return _monitor(db, auth, monitor_id)


@router.patch("/evals/monitors/{monitor_id}")
def monitor_patch(monitor_id: str, body: MonitorPatch, auth: EvalsManage, db: DBDep):
    if (r := _may_spend(auth)) is not None:
        return r
    m = _monitor(db, auth, monitor_id)
    try:
        return monitors.update(db, auth, uuid.UUID(m["id"]), status=body.status,
                               monthly_budget_usd=body.monthly_budget_usd)
    except evals.Refused as e:
        return refused(e)
