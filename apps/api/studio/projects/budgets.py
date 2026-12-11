# SPDX-License-Identifier: AGPL-3.0-or-later
"""Budgets: planned credits (USD) and GPU hours per project and per stage, against recorded spend.

Budgets are append-only; the current budget of a project (stage_id null) or a stage is its latest row,
so raising a budget keeps the history. After each usage entry (`usage.after_record`) the project's and
the stage's used percent is computed and each newly crossed threshold (80, 100) is stored once per
budget in `budget_alerts`; a fresh row notifies the project's producers and owners. `check()` answers
"would this run fit?" for generation quotes. The arithmetic lives in budget_math.py.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Numeric, select, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session as DB

from studio import usage
from studio.db.models import Base, Membership, Project, ProjectMember, User
from studio.deps import Auth, DBDep, load_project, require
from studio.people.permissions import LEADS, MANAGERS, limited_to_own_projects, register, role_matches
from studio.projects import activity, notifications
from studio.projects.budget_math import METRICS, Amount, Plan, check as math_check, percent, table, \
    thresholds_reached, warning as math_warning
from studio.projects.errors import ApiError
from studio.projects.models import ProjectStage
from studio.projects.stages import live_stages

BUDGET_VIEW = register("budget.view", LEADS, "See a project's budget, spend against it and its history.")
BUDGET_EDIT = register("budget.edit", MANAGERS, "Set a project's or a stage's budget.")

METRIC_WORDS = {"credits": "credits", "gpu_hours": "GPU hours"}
logged = getattr(activity, "logged", lambda fn: fn)  # pb1's activity-coverage marker


class Budget(Base):
    """Append-only: the app role may only INSERT and SELECT."""
    __tablename__ = "budgets"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    stage_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    credits_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    gpu_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    set_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    set_at: Mapped[dt.datetime] = mapped_column(server_default=text("clock_timestamp()"))


# --- loading -------------------------------------------------------------------------------------

def current(db: DB, project_id: uuid.UUID) -> dict[uuid.UUID | None, Budget]:
    """The latest budget row per scope: key None is the project's, a stage id a stage's."""
    rows = db.scalars(select(Budget).from_statement(text(
        "select distinct on (stage_id) * from budgets where project_id = :p "
        "order by stage_id, set_at desc, id")).params(p=project_id))
    return {b.stage_id: b for b in rows}


def plan_of(b: Budget | None) -> Plan | None:
    return None if b is None else Plan(credits=b.credits_usd, gpu_hours=b.gpu_hours)


def spend(db: DB, project_id: uuid.UUID) -> dict[uuid.UUID | None, Amount]:
    """What the project has spent, by stage (None = no stage)."""
    rows = db.execute(text(
        "select stage_id, coalesce(sum(cost_usd), 0), coalesce(sum(gpu_seconds), 0) / 3600 "
        "from usage_events where project_id = :p group by stage_id"), {"p": project_id})
    return {r[0]: Amount(Decimal(r[1]), Decimal(r[2])) for r in rows}


def _total(by_stage: dict) -> Amount:
    total = Amount()
    for a in by_stage.values():
        total = total + a
    return total


def scopes(db: DB, project_id: uuid.UUID, stage_id: uuid.UUID | None = None):
    """(scope, budget, spent) for the project's budget and, when given, the stage's."""
    budgets, by_stage = current(db, project_id), spend(db, project_id)
    out = []
    if None in budgets:
        out.append(("project", budgets[None], _total(by_stage)))
    if stage_id is not None and stage_id in budgets:
        out.append(("stage", budgets[stage_id], by_stage.get(stage_id, Amount())))
    return out


# --- alerts --------------------------------------------------------------------------------------

def _producers_and_owners(db: DB, project: Project) -> list[uuid.UUID]:
    found = []
    for m in db.scalars(select(Membership).where(Membership.org_id == project.org_id)):
        pm = db.get(ProjectMember, (project.id, m.user_id))
        role = pm.role if pm is not None else (None if limited_to_own_projects(m.role) else m.role)
        if role_matches(role, "owner", "producer"):
            found.append(m.user_id)
    return found


@usage.after_record
def after_usage(db: DB, project_id, stage_id) -> list[tuple[str, str, int]]:
    """Store newly crossed thresholds and notify producers and owners; returns what was new."""
    project_id = uuid.UUID(str(project_id))
    stage_id = uuid.UUID(str(stage_id)) if stage_id else None
    fresh = []
    for scope, b, spent in scopes(db, project_id, stage_id):
        for metric, threshold in thresholds_reached(plan_of(b), spent):
            inserted = db.execute(text(
                "insert into budget_alerts (budget_id, company_id, metric, threshold) "
                "values (:b, :c, :m, :t) on conflict do nothing returning budget_id"),
                {"b": b.id, "c": b.company_id, "m": metric, "t": threshold}).first()
            if inserted:
                fresh.append((scope, b, metric, threshold, percent(plan_of(b).get(metric), spent.get(metric))))
    if not fresh:
        return []
    project = db.get(Project, project_id)
    stage_names = _stage_names(db, project_id)
    people = _producers_and_owners(db, project)
    for scope, b, metric, threshold, pct in fresh:
        where = project.title if scope == "project" else f"{stage_names.get(b.stage_id, 'a stage')} of {project.title}"
        msg = (f"{where} has used {pct}% of its {METRIC_WORDS[metric]} budget" if threshold < 100
               else f"{where} is over its {METRIC_WORDS[metric]} budget ({pct}%)")
        for who in people:
            notifications.notify(db, project.company_id, who, "budget", msg,
                                 link=f"/p/{project.id}/budget", project_id=project.id)
    return [(s, m, t) for s, _, m, t, _ in fresh]


def check(db: DB, project_id: uuid.UUID, stage_kind: str | None, credits=None, gpu_hours=None) -> dict:
    """Would a run costing `credits` (USD) and `gpu_hours` fit the project's and stage's budgets?

    Returns {remaining: {credits, gpu_hours} (tightest, None = no budget), would_exceed: bool,
    by: {metric: overrun}, exceeds: {metric: "project"|"stage"}}. Generation quotes call this."""
    stage_id = usage.stage_of(db, project_id, stage_kind)
    plans = [(scope, plan_of(b), spent) for scope, b, spent in scopes(db, project_id, stage_id)]
    return math_check(plans, credits=credits, gpu_hours=gpu_hours)


def warning(db: DB, project_id: uuid.UUID) -> dict | None:
    """The desk banner: the highest threshold reached by the project's or a stage's current budget."""
    budgets, by_stage = current(db, project_id), spend(db, project_id)
    levels = []
    for stage_id, b in budgets.items():
        spent = _total(by_stage) if stage_id is None else by_stage.get(stage_id, Amount())
        for metric, threshold in thresholds_reached(plan_of(b), spent):
            pct = percent(plan_of(b).get(metric), spent.get(metric))
            levels.append(((stage_id, metric, pct), metric, threshold))
    worst = math_warning(levels)
    if worst is None:
        return None
    stage_id, metric, pct = worst["scope"]
    return {"metric": metric, "threshold": worst["level"], "percent": pct,
            "scope": "project" if stage_id is None else "stage",
            "stage_name": None if stage_id is None else _stage_names(db, project_id).get(stage_id)}


# --- shapes --------------------------------------------------------------------------------------

class BudgetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage_id: uuid.UUID | None = Field(default=None, description="Null sets the whole project's budget.")
    credits_usd: Decimal | None = Field(ge=0, max_digits=12, decimal_places=2)
    gpu_hours: Decimal | None = Field(ge=0, max_digits=10, decimal_places=2)


class BudgetRow(BaseModel):
    stage_id: uuid.UUID | None = Field(description="Null on the project row and the Other row.")
    name: str
    planned_usd: float | None
    planned_gpu_hours: float | None
    spent_usd: float
    spent_gpu_hours: float
    remaining_usd: float | None
    remaining_gpu_hours: float | None
    percent_usd: int | None
    percent_gpu_hours: int | None
    set_by_name: str | None
    set_at: dt.datetime | None


class BudgetOut(BaseModel):
    project: BudgetRow
    stages: list[BudgetRow]
    other: BudgetRow | None


class BudgetHistoryOut(BaseModel):
    id: uuid.UUID
    stage_id: uuid.UUID | None
    stage_name: str | None
    credits_usd: float | None
    gpu_hours: float | None
    set_by: uuid.UUID | None
    set_by_name: str | None
    set_at: dt.datetime


def _f(v) -> float | None:
    return None if v is None else float(v)


def _stage_names(db: DB, project_id: uuid.UUID) -> dict[uuid.UUID, str]:
    return {s.id: s.name for s in db.scalars(select(ProjectStage).where(ProjectStage.project_id == project_id))}


def _names(db: DB, ids) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def overview(db: DB, project: Project) -> dict:
    budgets, by_stage = current(db, project.id), spend(db, project.id)
    stages = [(s.id, s.name, s.kind) for s in live_stages(db, project.id)]
    t = table(plan_of(budgets.get(None)), {k: plan_of(b) for k, b in budgets.items() if k is not None},
              by_stage, stages)
    names = _names(db, [b.set_by for b in budgets.values()])

    def shape(r: dict, b: Budget | None, stage_id) -> dict:
        c, g = r["credits"], r["gpu_hours"]
        return dict(stage_id=stage_id, name=r["label"], planned_usd=_f(c["planned"]),
                    planned_gpu_hours=_f(g["planned"]), spent_usd=float(c["spent"]),
                    spent_gpu_hours=float(g["spent"]), remaining_usd=_f(c["remaining"]),
                    remaining_gpu_hours=_f(g["remaining"]), percent_usd=c["percent"],
                    percent_gpu_hours=g["percent"], set_by_name=names.get(b.set_by) if b else None,
                    set_at=b.set_at if b else None)

    rows = [r for r in t["stages"] if r["label"] != "Other" or r["stage_id"] is not None]
    other = next((r for r in t["stages"] if r["label"] == "Other" and r["stage_id"] is None), None)
    return {"project": shape(t["project"], budgets.get(None), None),
            "stages": [shape(r, budgets.get(r["stage_id"]), r["stage_id"]) for r in rows],
            "other": shape(other, None, None) if other else None}


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(tags=["budgets"])
BudgetView = Annotated[Auth, Depends(require(BUDGET_VIEW))]
BudgetEdit = Annotated[Auth, Depends(require(BUDGET_EDIT))]


@router.get("/projects/{project_id}/budget", response_model=BudgetOut)
def get_budget(project_id: uuid.UUID, auth: BudgetView, db: DBDep) -> dict:
    """Planned against spent: the project, each stage with a budget or spend, and Other (spend with
    no stage)."""
    return overview(db, load_project(db, auth, project_id))


@router.get("/projects/{project_id}/budget/history", response_model=list[BudgetHistoryOut])
def budget_history(project_id: uuid.UUID, auth: BudgetView, db: DBDep) -> list[dict]:
    """Every budget ever set on the project, newest first."""
    project = load_project(db, auth, project_id)
    rows = list(db.scalars(select(Budget).where(Budget.project_id == project.id)
                           .order_by(Budget.set_at.desc(), Budget.id)))
    names, stage_names = _names(db, [b.set_by for b in rows]), _stage_names(db, project.id)
    return [dict(id=b.id, stage_id=b.stage_id, stage_name=stage_names.get(b.stage_id),
                 credits_usd=_f(b.credits_usd), gpu_hours=_f(b.gpu_hours), set_by=b.set_by,
                 set_by_name=names.get(b.set_by), set_at=b.set_at) for b in rows]


def _money(b: Budget) -> str:
    parts = []
    if b.credits_usd is not None:
        parts.append(f"${b.credits_usd:,.2f}")
    if b.gpu_hours is not None:
        parts.append(f"{b.gpu_hours:g} GPU hours")
    return " and ".join(parts) or "no limit"


@router.put("/projects/{project_id}/budget", response_model=BudgetOut)
@logged
def set_budget(project_id: uuid.UUID, body: BudgetIn, auth: BudgetEdit, db: DBDep) -> dict:
    """Set the project's (stage_id null) or a stage's budget; earlier budgets stay in the history."""
    project = load_project(db, auth, project_id)
    stage_name = None
    if body.stage_id is not None:
        s = db.get(ProjectStage, body.stage_id)
        if s is None or s.project_id != project.id or s.removed_at is not None:
            raise ApiError(422, "no_such_stage", "That stage is not in this project.")
        stage_name = s.name
    b = Budget(company_id=project.company_id, project_id=project.id, stage_id=body.stage_id,
               credits_usd=body.credits_usd, gpu_hours=body.gpu_hours, set_by=auth.user_id)
    db.add(b)
    db.flush()
    db.refresh(b)
    activity.record(db, auth, project.id, "set", "budget", b.id,
                    f"{auth.user.name} set the {stage_name + ' ' if stage_name else ''}budget to {_money(b)}",
                    {"stage_id": str(b.stage_id) if b.stage_id else None, "credits_usd": _f(b.credits_usd),
                     "gpu_hours": _f(b.gpu_hours)})
    return overview(db, project)


@activity.register_link("budget")
def _budget_links(db: DB, project, ids):
    return {i: ("Budget", f"/p/{project.id}/budget", False) for i in ids}
