# SPDX-License-Identifier: AGPL-3.0-or-later
"""Running one round of one step: the `workflow.step` job.

The step's adapter calls the same route function the button calls, as the run's starter (their current
role, rebuilt now), inside the run's `run_scope` (agent-security 3.3): drafts are allowed, approvals,
deletions, gate decisions and spend beyond the run's budget are refused. The jobs that route queues are
tagged with `input.workflow = {run_id, step_key, round, prompt_version_id, model}` (their outputs' lineage
names the job, so every output leads back to its run, step and round), held back from the pool workers
(`run_after = infinity`, one attempt) and run here, in this process, so the run's scope covers them too.
Then the step run records the output, model, prompt version, cost and trace, and `workflow.advance` is
queued to take the next transition.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, text

from studio.agent import scope as run_scope
from studio.db import owner_engine, tenant_session
from studio.db.models import Job, Membership, ModelCall, Project, User
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.people.permissions import allows
from studio.projects.errors import ApiError
from studio.workflows import definition, registry
from studio.workflows.models import WorkflowRun, WorkflowStepRun

log = logging.getLogger("studio.workflows")
STEP_JOB = "workflow.step"
FAR = "infinity"


class StepRefused(Exception):
    """The step could not run: `reason` is a run pause reason (permission, budget, needs_human, step_failed)."""
    no_retry = True

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


@dataclasses.dataclass
class StepContext:
    db: Any
    auth: Any
    project: Project
    run: WorkflowRun
    step: definition.Step
    kind: registry.StepKind
    round: int
    inputs: dict[str, dict | None]
    previous: dict | None
    notes: list[str]
    prompt: Any = None  # ResolvedPrompt or None

    @property
    def model(self) -> str | None:
        return self.step.model

    @property
    def ceiling(self) -> float | None:
        """The most this round may cost: what is left of the run's budget (None without a budget)."""
        left = Decimal(self.run.budget_usd or 0) - Decimal(self.run.spent_usd or 0)
        return float(max(left, Decimal(0))) if Decimal(self.run.budget_usd or 0) > 0 else None

    def input(self, name: str) -> dict | None:
        return self.inputs.get(name)


# --- the run starter, rebuilt now ----------------------------------------------------------------------

def starter_auth(db, run: WorkflowRun, project: Project):
    """The starter's Auth on the project from their current membership; None when they are no longer a
    member (or may not see the project)."""
    from studio.deps import Auth, project_access
    user = db.get(User, run.started_by) if run.started_by else None
    if user is None:
        return None
    m = db.get(Membership, (project.org_id, user.id))
    if m is None:
        return None
    auth = Auth(user=user, session=None, company_id=run.company_id, org_id=m.org_id, role=m.role, via="system")
    found = project_access(db, auth, project.id)
    if found is None:
        return None
    auth.project_id, auth.project_role = project.id, found[1]
    return auth


# --- inputs ---------------------------------------------------------------------------------------------

def passed_output(db, run_id: uuid.UUID, step_key: str) -> dict | None:
    sr = db.scalars(select(WorkflowStepRun).where(WorkflowStepRun.run_id == run_id, WorkflowStepRun.step_key == step_key,
                                                  WorkflowStepRun.state == "passed")
                    .order_by(WorkflowStepRun.round.desc())).first()
    return sr.output_ref if sr else None


def resolve_inputs(db, run: WorkflowRun, step: definition.Step) -> dict[str, dict | None]:
    out: dict[str, dict | None] = {}
    for name, src in step.inputs.items():
        m = definition.STEP_REF.match(src)
        out[name] = passed_output(db, run.id, m.group(1)) if m else None  # project.<field>: the adapter reads it
    return out


# --- held-back jobs, run in this process ------------------------------------------------------------------

def tag(db, jobs: list[Job], marker: dict[str, Any], model_override: dict[str, Any]) -> None:
    for job in jobs:
        job.input = {**(job.input or {}), **model_override, "workflow": marker}
        job.max_attempts = 1
        db.flush()
        db.execute(text("update jobs set run_after = 'infinity' where id = :id and state = 'queued'"), {"id": job.id})


def claim(job_id: uuid.UUID) -> queue.Claimed | None:
    """Take one held-back job by id (owner role, like queue.claim)."""
    from studio.config import get_settings
    with owner_engine().begin() as c:
        row = c.execute(text("""
            update jobs set state = 'running', attempts = attempts + 1,
                   lease_until = now() + make_interval(secs => :lease),
                   started_at = coalesce(started_at, now()), updated_at = now(), run_after = now()
            where id = :id and state = 'queued'
            returning id, company_id, project_id, kind, pool, input, attempts, max_attempts, created_by
        """), {"id": job_id, "lease": get_settings().job_lease_seconds}).mappings().first()
        if row is None:
            return None
        c.execute(text("insert into job_events (company_id, job_id, kind, payload) "
                       "values (:c, :j, 'state', jsonb_build_object('state', 'running', 'attempt', :n))"),
                  {"c": row["company_id"], "j": row["id"], "n": row["attempts"]})
    return queue.Claimed(row["id"], row["company_id"], row["project_id"], row["kind"], row["pool"], row["input"] or {},
                         row["attempts"], row["max_attempts"], row["created_by"])


def run_inline(job_id: uuid.UUID) -> None:
    from studio.jobs.worker import Worker
    claimed = claim(job_id)
    if claimed is not None:
        Worker([]).run(claimed)


def cost_of(db, job_ids: list[uuid.UUID]) -> Decimal:
    if not job_ids:
        return Decimal(0)
    llm = db.scalar(select(func.coalesce(func.sum(ModelCall.cost_usd), 0)).where(ModelCall.job_id.in_(job_ids)))
    gen = db.execute(text("select coalesce(sum(cost_usd), 0) from generation_runs where job_id = any(:j)"),
                     {"j": list(job_ids)}).scalar()
    return Decimal(llm or 0) + Decimal(gen or 0)


# --- one round ------------------------------------------------------------------------------------------

def _context(db, run: WorkflowRun, sr: WorkflowStepRun) -> StepContext:
    d = definition.parse(run.definition)
    step = d.step(sr.step_key)
    kind = registry.get(step.kind)
    project = db.get(Project, run.project_id)
    auth = starter_auth(db, run, project)
    if auth is None:
        raise StepRefused("permission", "The person who started this run can no longer see the project.")
    if not allows(auth.project_role, kind.permission):
        raise StepRefused("permission", f"The person who started this run may no longer do this step "
                                        f"({kind.permission}).")
    prompt = None
    if step.prompt is not None:
        from studio.prompts import resolve
        prompt = resolve.resolve(db, run.company_id, step.prompt.prompt_id, pin=step.prompt.pin_version)
    return StepContext(db=db, auth=auth, project=project, run=run, step=step, kind=kind, round=sr.round,
                       inputs=resolve_inputs(db, run, step), previous=(sr.inputs or {}).get("previous"),
                       notes=list((sr.inputs or {}).get("revision_notes") or []), prompt=prompt)


def _refusal(e: Exception) -> StepRefused:
    if isinstance(e, StepRefused):
        return e
    if isinstance(e, run_scope.RunScopeRefused):
        return StepRefused("budget" if e.action == "spend" else "needs_human", e.detail if hasattr(e, "detail") else str(e))
    status = getattr(e, "status_code", None)
    detail = getattr(e, "detail", None) or str(e)
    if isinstance(detail, dict):
        detail = detail.get("detail") or str(detail)
    if status == 403:
        return StepRefused("permission", str(detail))
    if isinstance(e, (ApiError, HTTPException)):
        return StepRefused("needs_human", str(detail))
    return StepRefused("step_failed", f"{type(e).__name__}: {e}")


def execute(company_id: uuid.UUID, step_run_id: uuid.UUID) -> WorkflowStepRun:
    """Run one queued round of a step to its output (or a refusal recorded on the step run)."""
    with tenant_session(company_id) as db:
        sr = db.get(WorkflowStepRun, step_run_id)
        run = db.get(WorkflowRun, sr.run_id)
        if sr.state != "queued" or run.state not in ("running",):
            return sr
        sr.state = "running"
        budget_left = max(Decimal(run.budget_usd or 0) - Decimal(run.spent_usd or 0), Decimal(0))
        run_id, kind_name = run.id, definition.parse(run.definition).step(sr.step_key).kind
    jobs: list[uuid.UUID] = []
    try:
        with run_scope.run_scope(company_id, run_id, step_kinds=(kind_name,), budget_usd=budget_left,
                                 agent="workflow.step"):
            with tenant_session(company_id) as db:
                sr = db.get(WorkflowStepRun, step_run_id)
                run = db.get(WorkflowRun, sr.run_id)
                sc = _context(db, run, sr)
                started = sc.kind.start(sc)
                marker = {"run_id": str(run.id), "step_key": sr.step_key, "round": sr.round,
                          "prompt_version_id": str(sc.prompt.version_id) if sc.prompt else None, "model": sc.model}
                override = {"model": sc.model} if sc.model and sc.kind.model_kind == "text" else {}
                tag(db, started, marker, override)
                jobs = [j.id for j in started]
                sr.job_id = jobs[0] if jobs else None
                sr.model = sc.model or (started[0].input.get("model") if started else None)
                sr.prompt_version_id = sc.prompt.version_id if sc.prompt else None
            for job_id in jobs:
                run_inline(job_id)
    except Exception as e:  # noqa: BLE001 - every refusal becomes the step's outcome
        refusal = _refusal(e)
        log.info("workflow step %s refused: %s", step_run_id, refusal.detail)
        return _finish(company_id, step_run_id, jobs, error=refusal)
    return _finish(company_id, step_run_id, jobs)


def _finish(company_id, step_run_id, jobs: list[uuid.UUID], error: StepRefused | None = None) -> WorkflowStepRun:
    with tenant_session(company_id) as db:
        sr = db.get(WorkflowStepRun, step_run_id, with_for_update=True)
        run = db.get(WorkflowRun, sr.run_id, with_for_update=True)
        cost = cost_of(db, jobs)
        sr.cost_usd = cost
        run.spent_usd = Decimal(run.spent_usd or 0) + cost
        sr.ended_at = dt.datetime.now(dt.UTC)
        if jobs:
            sr.trace_id = jobs[0]
            db.execute(text("update traces set workflow = :w where job_id = any(:j)"),
                       {"w": str(run.id), "j": list(jobs)})
        rows = db.scalars(select(Job).where(Job.id.in_(jobs))).all() if jobs else []
        if sr.state == "cancelled" or run.state == "cancelled":  # cancelled meanwhile: keep the cost, nothing else
            sr.state = "cancelled"
            return sr
        failed = next((j for j in rows if j.state != "succeeded"), None)
        if error is None and failed is not None:
            error = StepRefused("step_failed" if failed.state != "cancelled" else "by_person",
                                failed.error or f"The {failed.kind} job {failed.state}.")
        if error is not None:
            sr.state, sr.error = ("cancelled" if error.reason == "by_person" else "failed"), error.detail
            sr.inputs = {**(sr.inputs or {}), "refusal": error.reason}
            return sr
        try:
            d = definition.parse(run.definition)
            kind = registry.get(d.step(sr.step_key).kind)
            project = db.get(Project, run.project_id)
            sc = StepContext(db=db, auth=None, project=project, run=run, step=d.step(sr.step_key), kind=kind,
                             round=sr.round, inputs={}, previous=None, notes=[])
            sr.output_ref = kind.output(sc, rows)
            sr.state = "judging"  # the advance decides: judge, wait for review, or pass
        except Exception as e:  # noqa: BLE001
            sr.state, sr.error = "failed", f"{type(e).__name__}: {e}"
            sr.inputs = {**(sr.inputs or {}), "refusal": "step_failed"}
        return sr


STEP_JOB_GEN = "workflow.step.gen"


def step_job_kind(pool: str) -> str:
    """The step job runs in its step kind's pool: generation steps wait for the gen pool, not the llm one."""
    return STEP_JOB_GEN if pool == "gen" else STEP_JOB


@handler(STEP_JOB_GEN, pool="gen", max_attempts=1)
@handler(STEP_JOB, pool="llm", max_attempts=1)
def step_job(ctx: JobContext) -> dict:
    sr = execute(ctx.company_id, uuid.UUID(ctx.input["step_run_id"]))
    from studio.workflows import runner
    runner.request_advance(ctx.company_id, sr.run_id, created_by=ctx.job.created_by, project_id=ctx.project_id)
    return {"step_run_id": str(sr.id), "state": sr.state, "output": sr.output_ref, "error": sr.error}


def provenance(db, lineage: dict | None) -> dict | None:
    """The run, step, round, prompt version and model behind an output, from its lineage's job."""
    job_id = (lineage or {}).get("job_id")
    if not job_id:
        return None
    job = db.get(Job, uuid.UUID(str(job_id)))
    wf = (job.input or {}).get("workflow") if job else None
    if not wf:
        return None
    return {**wf, "job_id": str(job.id), "model": wf.get("model") or (job.input or {}).get("model")}
