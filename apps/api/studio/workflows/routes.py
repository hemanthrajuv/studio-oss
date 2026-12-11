# SPDX-License-Identifier: AGPL-3.0-or-later
"""Workflow routes (design: "Endpoints"). Templates, the step kind catalogue, runs."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

import uuid
from decimal import Decimal
from typing import Literal

from studio.deps import Auth, AuthDep, DBDep, load_project, project_access, require
from studio.schemas import JobOut
from studio.people.permissions import allows
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.workflows import draft, perms, registry, runner, templates
from studio.workflows.models import WorkflowRun

router = APIRouter(tags=["workflows"])
Run = Annotated[Auth, Depends(require(perms.WORKFLOWS_RUN))]
Manage = Annotated[Auth, Depends(require(perms.WORKFLOWS_MANAGE))]


@router.get("/workflow-step-kinds")
def step_kinds(auth: Run) -> list[dict[str, Any]]:
    """The actions a workflow step may run: inputs, output type, paid marker, prompt and model kinds."""
    return registry.catalogue()



# --- templates -----------------------------------------------------------------------------------------------

class WorkflowTemplateIn(BaseModel):
    """A new template from a definition, or a clone of `source_id` (a template id or builtin:film-pipeline)
    at `source_version` (the latest when omitted)."""
    name: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=4000)
    definition: dict[str, Any] | None = None
    source_id: str | None = Field(default=None, max_length=80)
    source_version: int | None = Field(default=None, ge=1)
    note: str = Field(default="", max_length=2000)


class WorkflowVersionIn(BaseModel):
    base_version: int = Field(ge=0, description="The version this edit started from; a stale one is a 409.")
    definition: dict[str, Any]
    note: str = Field(default="", max_length=2000)


@router.get("/workflow-templates")
def list_templates(auth: Run, db: DBDep, archived: bool = False) -> list[dict[str, Any]]:
    """The built-in Film pipeline first, then the company's templates."""
    return templates.listing(db, archived=archived)


@router.get("/workflow-templates/{template_id}")
def get_template(template_id: str, auth: Run, db: DBDep) -> dict[str, Any]:
    return templates.detail(db, template_id)


@router.get("/workflow-templates/{template_id}/versions/{n}")
def get_template_version(template_id: str, n: int, auth: Run, db: DBDep) -> dict[str, Any]:
    return templates.version(db, template_id, n)


@router.post("/workflow-templates", status_code=status.HTTP_201_CREATED)
def create_template(body: WorkflowTemplateIn, auth: Manage, db: DBDep) -> dict[str, Any]:
    t = templates.create(db, auth, name=body.name, description=body.description, raw=body.definition,
                         source_id=body.source_id, source_version=body.source_version, note=body.note)
    return templates.detail(db, str(t.id))


@router.post("/workflow-templates/{template_id}/versions", status_code=status.HTTP_201_CREATED)
def save_version(template_id: str, body: WorkflowVersionIn, auth: Manage, db: DBDep) -> dict[str, Any]:
    """Save an edited definition as the next version (refused for the built-in: clone it)."""
    v = templates.new_version(db, auth, template_id, base_version=body.base_version, raw=body.definition,
                              note=body.note)
    return templates.version(db, template_id, v.version)


@router.post("/workflow-templates/{template_id}/archive")
def archive_template(template_id: str, auth: Manage, db: DBDep) -> dict[str, Any]:
    templates.archive(db, template_id)
    return templates.detail(db, template_id)



class WorkflowStartFrom(BaseModel):
    template_id: str = Field(max_length=80)
    version: int | None = Field(default=None, ge=1)


class WorkflowDraftIn(BaseModel):
    description: str = Field(min_length=1, max_length=8000)
    start_from: WorkflowStartFrom | None = None


@router.post("/workflow-templates/draft", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut,
             openapi_extra={"x-agent-tool": {"name": "draft_workflow_template", "kind": "write",
                                             "summary": "Draft a workflow template from a description"}})
def draft_template(body: WorkflowDraftIn, auth: Manage, db: DBDep):
    """Queue a copilot draft of a workflow definition. The job's result is a proposal (definition, diff
    against `start_from`, valid, problems); nothing is saved until the admin saves it as a version."""
    return draft.enqueue(db, auth, body.description, body.start_from.model_dump() if body.start_from else None)



# --- runs ----------------------------------------------------------------------------------------------------

class WorkflowQuoteIn(BaseModel):
    template_id: str = Field(max_length=80)
    version: int | None = Field(default=None, ge=1)
    max_rounds: int | None = Field(default=None, ge=1, le=10)


class WorkflowRunIn(WorkflowQuoteIn):
    mode: Literal["reviewed", "draft"] = "reviewed"
    budget_usd: Decimal | None = Field(default=None, ge=0, le=100000)
    accept_quote: bool = False


class WorkflowBudgetIn(BaseModel):
    budget_usd: Decimal = Field(ge=0, le=100000)
    accept_quote: bool = False


@router.post("/projects/{project_id}/workflow-runs/quote")
@activity.not_logged("a quote is an estimate; nothing is saved")
def quote_run(project_id: uuid.UUID, body: WorkflowQuoteIn, auth: Run, db: DBDep) -> dict[str, Any]:
    """Each paid step's estimate and the total at the round cap, before a run starts."""
    project = load_project(db, auth, project_id)
    pin = templates.pinned(db, body.template_id, body.version)
    defn = templates.validated(db, pin["definition"])
    rounds = body.max_rounds or defn.get("defaults", {}).get("max_rounds") or 3
    return {"template_id": pin["template_ref"], "version": pin["version"],
            **runner.quote(db, auth, project, defn, rounds)}


@router.post("/projects/{project_id}/workflow-runs", status_code=status.HTTP_201_CREATED)
@activity.logged
def start_run(project_id: uuid.UUID, body: WorkflowRunIn, auth: Run, db: DBDep) -> dict[str, Any]:
    """Start a run pinned to the template version; paid steps need `accept_quote` with a `budget_usd` cap."""
    project = load_project(db, auth, project_id)
    run = runner.create(db, auth, project, template_id=body.template_id, version=body.version, mode=body.mode,
                        max_rounds=body.max_rounds, budget_usd=body.budget_usd, accept_quote=body.accept_quote)
    activity.record(db, auth, project.id, "started", "workflow_run", run.id,
                    f"{auth.user.name} started the workflow {run.template_name} (v{run.template_version})",
                    {"mode": run.mode, "budget_usd": str(run.budget_usd)})
    return runner.detail(db, run)


@router.get("/projects/{project_id}/workflow-runs")
def list_runs(project_id: uuid.UUID, auth: Run, db: DBDep) -> list[dict[str, Any]]:
    from sqlalchemy import select
    load_project(db, auth, project_id)
    runs = db.scalars(select(WorkflowRun).where(WorkflowRun.project_id == project_id)
                      .order_by(WorkflowRun.created_at.desc())).all()
    return [runner.summary(r) for r in runs]


def _run(db, auth: Auth, run_id: uuid.UUID, *, lock: bool = False) -> WorkflowRun:
    run = db.get(WorkflowRun, run_id, with_for_update=lock)
    if run is None or project_access(db, auth, run.project_id) is None:  # another company's run: 404
        raise ApiError(404, "not_found", "No such workflow run.")
    return run


def _controls(db, auth: Auth, run_id: uuid.UUID) -> WorkflowRun:
    """The starter (still holding workflows.run on the project) or a workflow manager on the project."""
    run = _run(db, auth, run_id, lock=True)
    role = project_access(db, auth, run.project_id)[1]
    starter = run.started_by == auth.user.id and allows(role, perms.WORKFLOWS_RUN)
    if not starter and not allows(role, perms.WORKFLOWS_MANAGE):
        raise ApiError(403, "forbidden", "Only the person who started this run, or a workflow manager, can do that.",
                       permission=perms.WORKFLOWS_MANAGE)
    return run


@router.get("/workflow-runs/{run_id}")
def get_run(run_id: uuid.UUID, auth: AuthDep, db: DBDep) -> dict[str, Any]:
    """The run with every step's rounds: state, score and reasons, cost, trace and output."""
    return runner.detail(db, _run(db, auth, run_id))


@router.post("/workflow-runs/{run_id}/pause")
def pause_run(run_id: uuid.UUID, auth: AuthDep, db: DBDep) -> dict[str, Any]:
    return runner.detail(db, runner.pause_by_person(db, _controls(db, auth, run_id)))


@router.post("/workflow-runs/{run_id}/resume")
def resume_run(run_id: uuid.UUID, auth: AuthDep, db: DBDep) -> dict[str, Any]:
    run = _controls(db, auth, run_id)
    role = project_access(db, auth, run.project_id)[1]
    return runner.detail(db, runner.resume(db, auth, run, may_accept=allows(role, "content.approve")))


@router.post("/workflow-runs/{run_id}/cancel")
def cancel_run(run_id: uuid.UUID, auth: AuthDep, db: DBDep) -> dict[str, Any]:
    """Cancel the run and its running jobs; outputs already made stay."""
    return runner.detail(db, runner.cancel(db, _controls(db, auth, run_id)))


@router.post("/workflow-runs/{run_id}/budget")
def raise_budget(run_id: uuid.UUID, body: WorkflowBudgetIn, auth: AuthDep, db: DBDep) -> dict[str, Any]:
    """Raise (or set) the run's budget cap; a run paused on its budget goes on."""
    return runner.detail(db, runner.raise_budget(db, auth, _controls(db, auth, run_id), body.budget_usd,
                                                 body.accept_quote))


def routers() -> list[APIRouter]:
    return [router]
