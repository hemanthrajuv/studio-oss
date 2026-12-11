# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runs: the quote, starting a run, and `workflow.advance`, the one orchestrator.

`advance` locks the run row and takes at most one transition from what it reads: pass a finished round
(or judge it, or wait for review), open a revised round, pause, start the next ready step, or finish. It is
idempotent: run twice on the same state, the second finds nothing new (the unique `(run_id, step_key,
round)` key stops a double start). It is queued on start, when a step or judge job finishes, on an approval
of an item a run waits on, and on resume; after a transition it queues itself again to take the next one.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text

from studio.db import tenant_session
from studio.db.models import Job, Project
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.projects.errors import ApiError
from studio.workflows import definition, registry, steps, templates
from studio.workflows.models import WorkflowRun, WorkflowStepRun

log = logging.getLogger("studio.workflows")
JOB = "workflow.advance"
WORKFLOW_JOBS = (JOB, steps.STEP_JOB, steps.STEP_JOB_GEN, "workflow.judge")
ITEM_OUTPUTS = {"premise_version", "script_version", "breakdown_version"}
LIVE = ("running", "waiting_review")
ENDED = ("succeeded", "failed", "cancelled")


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --- quote ---------------------------------------------------------------------------------------------

def _rounds_of(step: definition.Step, max_rounds: int) -> int:
    """How many rounds a step may take: the round cap when a judge can send it back, else one."""
    kind = registry.get(step.kind)
    return max_rounds if kind.revisable and definition.has_rubric(step) else 1


def quote(db, auth, project: Project, defn: dict[str, Any], max_rounds: int) -> dict[str, Any]:
    """Each paid step's estimate (its quotes made in a savepoint and rolled back) and the total at the
    round cap. Steps that are not paid are listed at 0."""
    d = definition.parse(defn)
    probe = WorkflowRun(id=uuid.uuid4(), company_id=auth.company_id, project_id=project.id, definition=defn,
                        mode="draft", max_rounds=max_rounds, budget_usd=Decimal(0), spent_usd=Decimal(0),
                        started_by=auth.user.id)
    lines, total = [], Decimal(0)
    for st in d.steps:
        kind = registry.get(st.kind)
        each = Decimal(0)
        if kind.paid and kind.estimate:
            sc = steps.StepContext(db=db, auth=auth, project=project, run=probe, step=st, kind=kind, round=1,
                                   inputs={}, previous=None, notes=[])
            each = Decimal(str(kind.estimate(sc)))
        rounds = _rounds_of(st, max_rounds)
        lines.append({"step": st.key, "kind": st.kind, "paid": kind.paid, "per_round_usd": float(each),
                      "rounds": rounds, "max_usd": float(each * rounds)})
        total += each * rounds
    return {"lines": lines, "total_usd": float(total), "max_rounds": max_rounds,
            "paid": any(line["paid"] for line in lines), "at": now().isoformat()}


# --- start ---------------------------------------------------------------------------------------------

def create(db, auth, project: Project, *, template_id: str, version: int | None, mode: str, max_rounds: int | None,
           budget_usd: Decimal | None, accept_quote: bool) -> WorkflowRun:
    pin = templates.pinned(db, template_id, version)
    defn = templates.validated(db, pin["definition"])
    rounds = max_rounds or definition.parse(defn).defaults.max_rounds
    q = quote(db, auth, project, defn, rounds)
    if q["paid"]:
        if not accept_quote or budget_usd is None:
            raise ApiError(422, "quote_not_accepted", "This workflow has paid steps: accept the quote with a budget "
                                                      "cap before it starts.", quote=q)
        if budget_usd < 0:
            raise ApiError(422, "invalid_budget", "The budget cannot be negative.")
    run = WorkflowRun(company_id=auth.company_id, project_id=project.id, template_ref=pin["template_ref"],
                      template_version_id=pin["version_id"], template_version=pin["version"],
                      template_name=pin["name"], definition=defn, mode=mode, max_rounds=rounds,
                      budget_usd=budget_usd if budget_usd is not None else Decimal(0), quote=q,
                      accepted_by=auth.user.id if q["paid"] else None, accepted_at=now() if q["paid"] else None,
                      started_by=auth.user.id)
    db.add(run)
    db.flush()
    enqueue_advance(db, run, created_by=auth.user.id)
    return run


# --- the advance ---------------------------------------------------------------------------------------

def enqueue_advance(db, run: WorkflowRun, created_by: uuid.UUID | None = None) -> None:
    """Queue an advance for the run unless one is already waiting (in the caller's transaction)."""
    waiting = db.scalar(select(Job.id).where(Job.kind == JOB, Job.state == "queued",
                                             Job.input["run_id"].astext == str(run.id)).limit(1))
    if waiting is None:
        queue.enqueue(db, run.company_id, JOB, {"run_id": str(run.id)}, project_id=run.project_id,
                      created_by=created_by)


def request_advance(company_id, run_id, created_by=None, project_id=None) -> None:
    with tenant_session(company_id) as db:
        run = db.get(WorkflowRun, run_id)
        if run is not None and run.state in LIVE:
            enqueue_advance(db, run, created_by=created_by)


def _rounds(db, run_id) -> dict[str, list[WorkflowStepRun]]:
    by: dict[str, list[WorkflowStepRun]] = {}
    for sr in db.scalars(select(WorkflowStepRun).where(WorkflowStepRun.run_id == run_id)
                         .order_by(WorkflowStepRun.round)):
        by.setdefault(sr.step_key, []).append(sr)
    return by


def pause(run: WorkflowRun, reason: str, detail: str) -> str:
    run.state, run.pause_reason, run.pause_detail = "paused", reason, detail
    return f"paused:{reason}"


def _job_state(db, job_id) -> str | None:
    return db.scalar(select(Job.state).where(Job.id == job_id)) if job_id else None


def _start_round(db, run: WorkflowRun, step: definition.Step, round_: int, inputs: dict | None = None) -> WorkflowStepRun:
    kind = registry.get(step.kind)
    sr = WorkflowStepRun(company_id=run.company_id, run_id=run.id, step_key=step.key, round=round_, inputs=inputs or {})
    db.add(sr)
    db.flush()  # the unique (run, step, round) key refuses a second start here
    job = queue.enqueue(db, run.company_id, steps.step_job_kind(kind.pool), {"step_run_id": str(sr.id)},
                        project_id=run.project_id, created_by=run.started_by)
    sr.step_job_id = job.id
    sr.started_at = now()
    return sr


def advance(company_id, run_id) -> str:
    """Take at most one transition on the run; returns what it did ('idle' when nothing)."""
    with tenant_session(company_id) as db:
        run = db.get(WorkflowRun, run_id, with_for_update=True)
        if run is None or run.state not in LIVE:
            return "idle"
        out = _transition(db, run)
        run.updated_at = now()
        if out not in ("idle", "busy") and run.state in LIVE:
            enqueue_advance(db, run)
        return out


def _transition(db, run: WorkflowRun) -> str:
    d = definition.parse(run.definition)
    by = _rounds(db, run.id)
    for st in definition.order(d):
        rounds = by.get(st.key) or []
        if not rounds:
            continue
        sr = rounds[-1]
        if sr.state in ("queued", "running"):
            return _check_alive(db, run, st, sr)
        if sr.state == "judging":
            return _decide(db, run, st, sr, rounds)
        if sr.state == "waiting_review":
            return _review(db, run, st, sr)
        if sr.state == "failed":
            reason = (sr.inputs or {}).get("refusal") or "step_failed"
            return pause(run, reason, f"{st.title or st.key}: {sr.error or 'the step failed'}")
        if sr.state == "cancelled":
            return pause(run, "by_person", f"{st.title or st.key} was cancelled.")
        if sr.state == "capped":
            return "idle"  # paused with round_cap; a resume decides
    return _start_next(db, run, d, by)


def _check_alive(db, run, st, sr) -> str:
    """A round whose step job ended without finishing it (a worker died, or it was held while paused)."""
    state = _job_state(db, sr.step_job_id)
    if state in ("queued", "running"):
        return "busy"
    if sr.state == "queued" or sr.job_id is None:
        # nothing was started for this round: run it again with a new step job (no spend repeated)
        sr.state = "queued"
        job = queue.enqueue(db, run.company_id, steps.step_job_kind(registry.get(st.kind).pool),
                            {"step_run_id": str(sr.id)}, project_id=run.project_id, created_by=run.started_by)
        sr.step_job_id = job.id
        return "requeued"
    sr.state, sr.error, sr.ended_at = "failed", "The worker stopped during this step.", now()
    sr.inputs = {**(sr.inputs or {}), "refusal": "step_failed"}
    return pause(run, "step_failed", f"{st.title or st.key}: the worker stopped during this step.")


def _decide(db, run, st: definition.Step, sr: WorkflowStepRun, rounds: list[WorkflowStepRun]) -> str:
    gate = st.gate
    if gate.type == "none":
        sr.state, sr.ended_at = "passed", sr.ended_at or now()
        return "passed"
    rubric = definition.has_rubric(st)
    if run.mode == "reviewed" or not rubric:
        # reviewed mode: every human or judge gate waits for the project's normal approval (the judge's
        # score, when there is a rubric, is advice only); draft mode without a rubric waits for a person too
        if rubric and sr.judge_job_id is None:
            sr.judge_advisory = True
            sr.judge_job_id = _enqueue_judge(db, run, sr).id
        sr.state = "waiting_review"
        run.state = "waiting_review"
        run.pause_detail = f"Waiting for review of {st.title or st.key}" + (f" at {gate.stage_gate}." if gate.stage_gate else ".")
        return "waiting_review"
    if sr.judge_job_id is None:
        sr.judge_job_id = _enqueue_judge(db, run, sr).id
        return "judging"
    if sr.judge_score is None:
        if _job_state(db, sr.judge_job_id) in ("queued", "running"):
            return "busy"
        err = (sr.judge_reasons or {}).get("error") or "the judge gave no score"
        sr.state, sr.error = "failed", f"Judge: {err}"
        sr.inputs = {**(sr.inputs or {}), "refusal": "step_failed"}
        return pause(run, "step_failed", f"{st.title or st.key}: the judge failed ({err}).")
    score = float(sr.judge_score)
    if score >= float(gate.pass_score) and not (sr.judge_reasons or {}).get("critical_failed"):
        sr.state, sr.ended_at = "passed", now()
        return "passed"
    judged = [r for r in rounds if r.judge_score is not None]
    if len(judged) >= run.max_rounds or not registry.get(st.kind).revisable:
        sr.state, sr.ended_at = "capped", now()
        best = max(judged, key=lambda r: (float(r.judge_score), r.round))
        best.needs_look = True
        return pause(run, "round_cap", f"{st.title or st.key}: round cap reached ({len(judged)} rounds below "
                                       f"{gate.pass_score}); round {best.round} scored best ({float(best.judge_score):.2f}).")
    sr.state, sr.ended_at = "failed", now()
    sr.error = f"Sent back: scored {score:.2f}, below {gate.pass_score}."
    sr.inputs = {**(sr.inputs or {}), "refusal": "sent_back"}
    _start_round(db, run, st, sr.round + 1, {"previous": sr.output_ref,
                                             "revision_notes": (sr.judge_reasons or {}).get("reasons") or []})
    return "sent_back"


def _enqueue_judge(db, run, sr) -> Job:
    return queue.enqueue(db, run.company_id, "workflow.judge", {"step_run_id": str(sr.id)}, project_id=run.project_id,
                         created_by=run.started_by)


def _review(db, run, st: definition.Step, sr: WorkflowStepRun) -> str:
    approved = _approved_output(db, run, st, sr)
    if approved is None:
        run.state = "waiting_review"
        return "idle"
    sr.output_ref = approved
    sr.state, sr.ended_at = "passed", now()
    run.state, run.pause_detail = "running", None
    return "approved"


def _approved_output(db, run, st: definition.Step, sr: WorkflowStepRun) -> dict | None:
    """The output a person passed: the item's approved version (possibly newer, made from a note), a
    passed stage gate, or a person's resume of a step with neither."""
    from studio.writing.models import WorkItem, WorkVersion
    out = dict(sr.output_ref or {})
    if out.get("type") in ITEM_OUTPUTS and out.get("id"):
        v = db.get(WorkVersion, uuid.UUID(out["id"]))
        it = db.get(WorkItem, v.item_id) if v else None
        av = db.get(WorkVersion, it.approved_version_id) if it is not None and it.approved_version_id else None
        if av is not None and av.n >= v.n:  # this round's version, or a later one (made from a note)
            return {**out, "id": str(av.id), "version": av.n,
                    "approved": True, "produced_id": out["id"]}
    if out.get("type") == "card_versions" and out.get("ids"):
        vs = db.scalars(select(WorkVersion).where(WorkVersion.id.in_([uuid.UUID(i) for i in out["ids"]]))).all()
        items = [db.get(WorkItem, v.item_id) for v in vs]
        newer = [db.get(WorkVersion, i.approved_version_id) if i is not None and i.approved_version_id else None
                 for i in items]
        if items and all(a is not None and a.n >= v.n for a, v in zip(newer, vs)):
            return {**out, "ids": [str(i.approved_version_id) for i in items], "approved": True}
    if st.gate.stage_gate and _stage_passed(db, run.project_id, st.gate.stage_gate, since=sr.ended_at):
        return {**out, "approved": True}
    if (sr.inputs or {}).get("accepted_by"):
        return {**out, "approved": True}
    return None


def _stage_passed(db, project_id, gate_name: str, since: dt.datetime | None) -> bool:
    """The stage gate passed after the round's output was made (an earlier pass is not a review of it)."""
    from studio.projects import gates
    from studio.projects.stages import live_stages
    for s in live_stages(db, project_id):
        if (s.gate or "").strip().lower() == gate_name.strip().lower():
            p = gates.latest_pass(db, s.id)
            return gates.is_passed(p) and (since is None or p.passed_at >= since)
    return False


def _start_next(db, run: WorkflowRun, d: definition.Definition, by: dict[str, list[WorkflowStepRun]]) -> str:
    passed = {k for k, rs in by.items() if rs and rs[-1].state == "passed"}
    for st in definition.order(d):
        if st.key in by:
            continue
        if not all(a in passed for a in st.after):
            continue
        kind = registry.get(st.kind)
        if kind.paid:
            refused = _budget_guard(db, run, st, kind)
            if refused:
                return refused
        _start_round(db, run, st, 1)
        return f"started:{st.key}"
    if all(st.key in passed for st in d.steps):
        run.state, run.ended_at, run.pause_reason, run.pause_detail = "succeeded", now(), None, None
        return "succeeded"
    return "idle"


def _budget_guard(db, run: WorkflowRun, st: definition.Step, kind: registry.StepKind) -> str | None:
    """Before a paid round: its quote must fit what is left of the budget, or the run pauses (`budget`)."""
    project = db.get(Project, run.project_id)
    auth = steps.starter_auth(db, run, project)
    if auth is None:
        return pause(run, "permission", "The person who started this run can no longer see the project.")
    sc = steps.StepContext(db=db, auth=auth, project=project, run=run, step=st, kind=kind, round=1, inputs={},
                           previous=None, notes=[])
    try:
        est = Decimal(str(kind.estimate(sc))) if kind.estimate else Decimal(0)
    except Exception as e:  # noqa: BLE001 - a step that cannot be quoted cannot start
        return pause(run, "needs_human", f"{st.title or st.key}: could not be quoted ({getattr(e, 'detail', e)}).")
    left = Decimal(run.budget_usd or 0) - Decimal(run.spent_usd or 0)
    if est > left:
        return pause(run, "budget", f"{st.title or st.key} is quoted at ${est:.2f}, more than the ${max(left, 0):.2f} "
                                    f"left of the budget. Raise the budget or stop the run.")
    return None


@handler(JOB, pool="llm", max_attempts=3)
def advance_job(ctx: JobContext) -> dict:
    return {"run_id": ctx.input["run_id"], "did": advance(ctx.company_id, uuid.UUID(ctx.input["run_id"]))}


# --- people's controls -----------------------------------------------------------------------------------

def pause_by_person(db, run: WorkflowRun) -> WorkflowRun:
    if run.state not in LIVE:
        raise ApiError(409, "not_running", f"This run is {run.state}.")
    pause(run, "by_person", "Paused by a person.")
    return run


def resume(db, auth, run: WorkflowRun, may_accept: bool = False) -> WorkflowRun:
    """Resume a paused run, or accept a waiting step that has no approval to wait for. A round-capped step
    passes with its best round (the person's decision); a failed round is tried again as a new round."""
    if run.state == "waiting_review":
        if not may_accept:  # accepting a gated output is an approval: it needs the approver's permission
            raise ApiError(403, "forbidden", "Accepting this step's output needs the approve permission.",
                           permission="content.approve")
        by = _rounds(db, run.id)
        for rs in by.values():
            sr = rs[-1]
            if sr.state == "waiting_review":
                st = definition.parse(run.definition).step(sr.step_key)
                if sr.output_ref and sr.output_ref.get("type") not in ITEM_OUTPUTS and not st.gate.stage_gate:
                    sr.inputs = {**(sr.inputs or {}), "accepted_by": str(auth.user.id)}
        enqueue_advance(db, run, created_by=auth.user.id)
        return run
    if run.state != "paused":
        raise ApiError(409, "not_paused", f"This run is {run.state}.")
    d = definition.parse(run.definition)
    by = _rounds(db, run.id)
    for st in definition.order(d):
        rs = by.get(st.key) or []
        if not rs:
            continue
        last = rs[-1]
        if last.state == "capped":
            if not may_accept:  # passing the best capped round is a person's approval of it
                raise ApiError(403, "forbidden", "Passing the best round needs the approve permission.",
                               permission="content.approve")
            best = max((r for r in rs if r.judge_score is not None), key=lambda r: (float(r.judge_score), r.round))
            best.state = "passed"
            best.inputs = {**(best.inputs or {}), "accepted_by": str(auth.user.id)}
        elif last.state in ("failed", "cancelled") and (last.inputs or {}).get("refusal") != "sent_back":
            _start_round(db, run, st, last.round + 1, {k: v for k, v in (last.inputs or {}).items()
                                                       if k in ("previous", "revision_notes")})
    run.state, run.pause_reason, run.pause_detail = "running", None, None
    enqueue_advance(db, run, created_by=auth.user.id)
    return run


def cancel(db, run: WorkflowRun) -> WorkflowRun:
    """Cancel the run and its running jobs; every output already made stays on the project."""
    if run.state in ENDED:
        raise ApiError(409, "ended", f"This run is {run.state}.")
    jobs = db.scalars(select(Job).where(Job.state.in_(("queued", "running")), Job.company_id == run.company_id,
                                        (Job.input["workflow"]["run_id"].astext == str(run.id))
                                        | (Job.input["run_id"].astext == str(run.id)))).all()
    srs = db.scalars(select(WorkflowStepRun).where(WorkflowStepRun.run_id == run.id)).all()
    ids = {sr.step_job_id for sr in srs} | {sr.judge_job_id for sr in srs} | {sr.job_id for sr in srs}
    jobs += db.scalars(select(Job).where(Job.id.in_([i for i in ids if i]), Job.state.in_(("queued", "running")))).all()
    for job in {j.id: j for j in jobs}.values():
        queue.cancel(db, job)
    for sr in srs:
        if sr.state in ("queued", "running", "judging", "waiting_review"):
            sr.state, sr.ended_at = "cancelled", now()
    run.state, run.ended_at, run.pause_reason = "cancelled", now(), None
    run.pause_detail = "Cancelled by a person."
    return run


def raise_budget(db, auth, run: WorkflowRun, budget_usd: Decimal, accept_quote: bool) -> WorkflowRun:
    if run.state in ENDED:
        raise ApiError(409, "ended", f"This run is {run.state}.")
    if not accept_quote:
        raise ApiError(422, "quote_not_accepted", "Say yes to the new budget cap.")
    if budget_usd < Decimal(run.spent_usd or 0):
        raise ApiError(422, "invalid_budget", f"The run has already spent ${Decimal(run.spent_usd):.2f}.")
    run.budget_usd, run.accepted_by, run.accepted_at = budget_usd, auth.user.id, now()
    if run.state == "paused" and run.pause_reason == "budget":
        run.state, run.pause_reason, run.pause_detail = "running", None, None
        enqueue_advance(db, run, created_by=auth.user.id)
    return run


# --- reading ---------------------------------------------------------------------------------------------

def _f(x) -> float | None:
    return float(x) if x is not None else None


def round_out(sr: WorkflowStepRun) -> dict[str, Any]:
    return {"id": str(sr.id), "round": sr.round, "state": sr.state, "output": sr.output_ref,
            "judge_score": _f(sr.judge_score), "judge_reasons": sr.judge_reasons, "judge_advisory": sr.judge_advisory,
            "needs_look": sr.needs_look, "model": sr.model, "cost_usd": _f(sr.cost_usd) or 0.0,
            "trace_id": str(sr.trace_id) if sr.trace_id else None, "job_id": str(sr.job_id) if sr.job_id else None,
            "step_job_id": str(sr.step_job_id) if sr.step_job_id else None,
            "prompt_version_id": str(sr.prompt_version_id) if sr.prompt_version_id else None,
            "revision_notes": (sr.inputs or {}).get("revision_notes") or [], "error": sr.error,
            "started_at": sr.started_at.isoformat() if sr.started_at else None,
            "ended_at": sr.ended_at.isoformat() if sr.ended_at else None}


def detail(db, run: WorkflowRun) -> dict[str, Any]:
    d = definition.parse(run.definition)
    by = _rounds(db, run.id)
    return {**summary(run), "definition": run.definition, "quote": run.quote,
            "steps": [{"key": st.key, "kind": st.kind, "title": st.title or registry.get(st.kind).title,
                       "gate": st.gate.model_dump(), "state": (by.get(st.key) or [None])[-1].state if by.get(st.key) else "pending",
                       "rounds": [round_out(sr) for sr in by.get(st.key, [])]} for st in definition.order(d)]}


def summary(run: WorkflowRun) -> dict[str, Any]:
    return {"id": str(run.id), "project_id": str(run.project_id), "template_ref": run.template_ref,
            "template_version": run.template_version, "template_name": run.template_name, "mode": run.mode,
            "state": run.state, "pause_reason": run.pause_reason, "pause_detail": run.pause_detail,
            "max_rounds": run.max_rounds, "budget_usd": _f(run.budget_usd) or 0.0, "spent_usd": _f(run.spent_usd) or 0.0,
            "started_by": str(run.started_by) if run.started_by else None,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "ended_at": run.ended_at.isoformat() if run.ended_at else None}


# --- approvals wake waiting runs ---------------------------------------------------------------------------

def _on_item_approved(db, item, version, by) -> None:
    waiting = db.scalars(select(WorkflowRun).where(WorkflowRun.project_id == item.project_id,
                                                   WorkflowRun.state == "waiting_review")).all()
    for run in waiting:
        enqueue_advance(db, run, created_by=by)


def _register() -> None:
    from studio.writing import docs
    for kind in ("premise", "script", "breakdown", "card"):
        docs.on_approved(kind, _on_item_approved)


_register()
