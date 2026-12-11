# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for the workflow tests: definitions, a run row made directly, and one round of a step."""
import uuid
from decimal import Decimal

from studio.db import tenant_session
from studio.workflows.models import WorkflowRun, WorkflowStepRun


def step(key, kind, *, after=(), inputs=None, gate=None, model=None, prompt=None, **extra):
    s = {"key": key, "kind": kind, "after": list(after), "inputs": inputs or {}, "gate": gate or {"type": "none"}}
    if model:
        s["model"] = model
    if prompt:
        s["prompt"] = prompt
    return {**s, **extra}


def definition(*steps, max_rounds=3):
    return {"schema": "studio.workflow/1", "steps": list(steps), "defaults": {"max_rounds": max_rounds}}


def make_run(person, project_id, defn, *, mode="draft", budget="0", max_rounds=3, user_id=None) -> uuid.UUID:
    """A running run of `defn` on the project, started by `person` (or `user_id`), with no step runs yet."""
    with tenant_session(person.company_id) as db:
        run = WorkflowRun(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(str(project_id)),
                          template_ref="test", template_version=1, template_name="Test", definition=defn, mode=mode,
                          max_rounds=max_rounds, budget_usd=Decimal(budget),
                          started_by=user_id or uuid.UUID(person.me["user"]["id"]))
        db.add(run)
        db.flush()
        return run.id


def queue_round(person, run_id, key, round_=1, inputs=None) -> uuid.UUID:
    with tenant_session(person.company_id) as db:
        sr = WorkflowStepRun(company_id=uuid.UUID(person.company_id), run_id=run_id, step_key=key, round=round_,
                             inputs=inputs or {})
        db.add(sr)
        db.flush()
        return sr.id


def step_run(person, step_run_id) -> WorkflowStepRun:
    with tenant_session(person.company_id) as db:
        sr = db.get(WorkflowStepRun, step_run_id)
        db.expunge(sr)
        return sr


def run_row(person, run_id) -> WorkflowRun:
    with tenant_session(person.company_id) as db:
        r = db.get(WorkflowRun, run_id)
        db.expunge(r)
        return r


WORKFLOW_KINDS = ("workflow.advance", "workflow.step", "workflow.step.gen", "workflow.judge")


def queued_workflow_jobs(person) -> list:
    from sqlalchemy import select

    from studio.db.models import Job
    with tenant_session(person.company_id) as db:
        return list(db.scalars(select(Job.id).where(Job.kind.in_(WORKFLOW_KINDS), Job.state == "queued")
                               .order_by(Job.created_at)))


def drain(person, limit: int = 60, until=None) -> int:
    """Run the company's queued workflow jobs (advance, step, judge) in order until none are left, or `until()`
    is true after a job; returns how many ran."""
    from studio.jobs.worker import Worker
    from studio.workflows import steps
    n = 0
    while n < limit:
        ids = queued_workflow_jobs(person)
        if not ids:
            return n
        claimed = steps.claim(ids[0])
        if claimed is not None:
            Worker([]).run(claimed)
        n += 1
        if until is not None and until():
            return n
    raise AssertionError(f"workflow jobs still queued after {limit}")
