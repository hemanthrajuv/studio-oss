# SPDX-License-Identifier: AGPL-3.0-or-later
"""The project desk (`GET /projects/{id}/desk`) and the home page (`GET /home`).

The desk shows the stage rail with gate states, the one next step, what is blocked and by which gate,
recent activity, the budget banner and progress (passed gates / gated stages). The next step is, in
order: a gate that needs a look; the current gate when this person can pass it; the current stage's
feature steps (`registry.next_steps`); this person's earliest due open task; "Open <stage>".
A client (guest) sees a reduced desk: stages, current stage and progress only.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Project
from studio.deps import Auth, AuthDep, DBDep, load_project, project_access, require
from studio.people.permissions import allows, limited_to_own_projects
from studio.projects import budgets, gates, next_step, registry, tasks
from studio.projects.models import ProjectStage
from studio.projects.next_step import OpenTask, StageView, Step
from studio.projects.schemas import ActivityOut
from studio.projects.stages import is_solo, live_stages

# fn(db, project) -> str | None: the project's logline, registered by the change that owns it.
LOGLINES: list[Callable] = []


def logline(fn: Callable) -> Callable:
    LOGLINES.append(fn)
    return fn


# --- shapes --------------------------------------------------------------------------------------

class NextStep(BaseModel):
    text: str
    link: str | None
    kind: str


class BlockedItem(BaseModel):
    text: str
    gate: str
    link: str | None
    task_id: uuid.UUID | None


class BudgetWarning(BaseModel):
    metric: Literal["credits", "gpu_hours"]
    threshold: int
    percent: int | None
    scope: Literal["project", "stage"]
    stage_name: str | None


class DeskStage(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    gate: str | None
    state: Literal["none", "open", "passed", "needs_look"]
    current: bool
    locked: bool
    waiting_for: str | None


class DeskOut(BaseModel):
    project_id: uuid.UUID
    title: str
    stage: DeskStage | None
    stages: list[DeskStage]
    next: NextStep | None
    blocked: list[BlockedItem]
    activity: list[ActivityOut]
    budget_warning: BudgetWarning | None
    progress: float


class HomeProject(BaseModel):
    id: uuid.UUID
    title: str
    logline: str | None
    stage_name: str | None
    progress: float | None
    due_on: dt.date | None
    next: NextStep | None


class NeedsItem(BaseModel):
    kind: Literal["task", "gate", "needs_look", "budget"]
    text: str
    link: str | None
    project_id: uuid.UUID
    project_title: str
    due_on: dt.date | None


class HomeOut(BaseModel):
    projects: list[HomeProject]
    needs_you: list[NeedsItem]


# --- building blocks -----------------------------------------------------------------------------

@dataclasses.dataclass
class Rail:
    stages: list[ProjectStage]
    views: list[StageView]

    @property
    def current(self) -> StageView | None:
        return next_step.current_stage(self.views)

    def stage(self, view: StageView | None) -> ProjectStage | None:
        return None if view is None else next(s for s in self.stages if s.id == view.id)


def rail(db: DB, project: Project) -> Rail:
    stages = live_stages(db, project.id)
    views = []
    for s in stages:
        state = gates.stage_state(db, project, s)
        views.append(StageView(id=s.id, kind=s.kind, name=s.name, gate=s.gate,
                               passed=state in ("passed", "needs_look"), needs_look=state == "needs_look"))
    return Rail(stages, views)


def _progress(r: Rail) -> float | None:
    p = next_step.progress(r.views)
    return p["passed"] / p["gated"] if p["gated"] else None


def _as_auth(auth: Auth, project: Project, role: str) -> Auth:
    return dataclasses.replace(auth, project_id=project.id, project_role=role)


def gate_steps(db: DB, auth: Auth, project: Project, r: Rail) -> tuple[list[Step], list[Step]]:
    """(needs-a-look steps, approvable steps) for this person on this project."""
    if not allows(auth.project_role, "gates.approve"):
        return [], []
    base = f"/p/{project.id}"
    look, approve = [], []
    for s, v in zip(r.stages, r.views):
        if v.needs_look and gates.can_approve(db, auth, project, s):
            look.append(Step(kind="needs_look", label=f"{s.gate} ({s.name}) needs a look", link=base,
                             stage_kind=s.kind, item_type="gate", item_id=s.id))
    cur = r.stage(r.current)
    if cur is not None and cur.gate and not gates.is_passed(gates.latest_pass(db, cur.id)) \
            and gates.can_approve(db, auth, project, cur) and not registry.unmet(db, project, cur.kind):
        approve.append(Step(kind="approve", label=f"Pass {cur.gate} ({cur.name})", link=base,
                            stage_kind=cur.kind, item_type="gate", item_id=cur.id))
    return look, approve


def _my_open_tasks(db: DB, auth: Auth, project: Project, blocked: dict) -> list[tasks.Task]:
    mine = tasks.Task.assignee_id == auth.user_id
    if auth.org_id is not None and is_solo(db, auth.org_id):
        mine = mine | (tasks.Task.assignee_id.is_(None) & (tasks.Task.created_by == auth.user_id))
    rows = db.scalars(select(tasks.Task).where(tasks.Task.project_id == project.id, mine,
                                               tasks.Task.deleted_at.is_(None), tasks.Task.status != "done"))
    return [t for t in rows if blocked.get(t.stage_id) is None]


def next_for(db: DB, auth: Auth, project: Project, r: Rail, blocked: dict) -> Step | None:
    look, approve = gate_steps(db, auth, project, r)
    feature = []
    cur = r.current
    if cur is not None and not look and not approve:
        feature = [Step(kind=s.kind or "feature", label=s.text, link=s.link, stage_kind=cur.kind)
                   for s in registry.steps(db, project, cur.kind, auth)]
    kinds = {s.id: s.kind for s in r.stages}
    open_tasks = [OpenTask(id=t.id, title=t.title, due_on=t.due_on, created_at=t.created_at,
                           stage_kind=kinds.get(t.stage_id))
                  for t in _my_open_tasks(db, auth, project, blocked)]
    return next_step.derive(current=cur, needs_look=look, approvable=approve, feature=feature,
                            open_tasks=open_tasks, project_link=f"/p/{project.id}")


def _step_out(s: Step | None) -> dict | None:
    return None if s is None else {"text": s.label, "link": s.link, "kind": s.kind}


def blocked_items(db: DB, project: Project, blocked: dict) -> list[dict]:
    rows = db.scalars(select(tasks.Task).where(tasks.Task.project_id == project.id,
                                               tasks.Task.deleted_at.is_(None), tasks.Task.status != "done")
                      .order_by(tasks.Task.due_on.nulls_last(), tasks.Task.created_at))
    return [{"text": t.title, "gate": blocked[t.stage_id].gate, "link": tasks.board_link(project.id),
             "task_id": t.id} for t in rows if blocked.get(t.stage_id) is not None]


def recent_activity(db: DB, auth: Auth, project: Project) -> list:
    from studio.projects.routes import list_activity
    return list_activity(project.id, auth, db, limit=10).items


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(tags=["desk"])
ProjectView = Annotated[Auth, Depends(require("projects.view"))]


@router.get("/projects/{project_id}/desk", openapi_extra={"x-agent-tool": {"name": "project_desk", "kind": "read", "summary": "See what is next on project {project_id}"}}, response_model=DeskOut)
def desk(project_id: uuid.UUID, auth: ProjectView, db: DBDep) -> dict:
    """The project desk. Guests (clients) get stages, current stage and progress only."""
    project = load_project(db, auth, project_id)
    r = rail(db, project)
    rail_out = next_step.states(r.views)
    current = next((s for s in rail_out if s["current"]), None)
    out = {"project_id": project.id, "title": project.title, "stage": current, "stages": rail_out,
           "next": None, "blocked": [], "activity": [], "budget_warning": None,
           "progress": _progress(r) or 0.0}
    if limited_to_own_projects(auth.project_role):
        return out
    blocked = tasks.blockers(db, project.id)
    out["next"] = _step_out(next_for(db, auth, project, r, blocked))
    out["blocked"] = blocked_items(db, project, blocked)
    if allows(auth.project_role, "activity.view"):
        out["activity"] = recent_activity(db, auth, project)
    if allows(auth.project_role, budgets.BUDGET_VIEW):
        out["budget_warning"] = budgets.warning(db, project.id)
    return out


def _logline(db: DB, project: Project) -> str | None:
    for fn in LOGLINES:
        text = fn(db, project)
        if text:
            return text
    return None


@router.get("/home", response_model=HomeOut)
def home(auth: AuthDep, db: DBDep) -> dict:
    """The workspace's projects this person can see, each with its stage, progress, due date and next
    step (none for guests), and "Needs you": open tasks, gates to pass or look at again, and budget
    warnings, earliest due first."""
    if auth.org_id is None:
        return {"projects": [], "needs_you": []}
    projects, needs = [], []
    for p in db.scalars(select(Project).where(Project.org_id == auth.org_id).order_by(Project.created_at.desc())):
        found = project_access(db, auth, p.id)
        if found is None:
            continue
        project, role = found
        me = _as_auth(auth, project, role)
        r = rail(db, project)
        cur = r.current
        guest = limited_to_own_projects(role)
        step = None
        if not guest:
            blocked = tasks.blockers(db, project.id)
            step = next_for(db, me, project, r, blocked)
            look, approve = gate_steps(db, me, project, r)
            for s in look:
                needs.append({"kind": "needs_look", "text": f"{s.label} on {project.title}", "link": s.link,
                              "project_id": project.id, "project_title": project.title, "due_on": project.due_on})
            for s in approve:
                needs.append({"kind": "gate", "text": f"{s.label} on {project.title}", "link": s.link,
                              "project_id": project.id, "project_title": project.title, "due_on": project.due_on})
            if allows(role, budgets.BUDGET_VIEW):
                w = budgets.warning(db, project.id)
                if w is not None:
                    where = project.title if w["scope"] == "project" else f"{w['stage_name']} of {project.title}"
                    needs.append({"kind": "budget", "link": f"/p/{project.id}/budget", "project_id": project.id,
                                  "project_title": project.title, "due_on": None,
                                  "text": f"{where} has used {w['percent']}% of its "
                                          f"{budgets.METRIC_WORDS[w['metric']]} budget"})
        projects.append({"id": project.id, "title": project.title, "logline": _logline(db, project),
                         "stage_name": cur.name if cur else None, "progress": _progress(r),
                         "due_on": project.due_on, "next": _step_out(step)})
    for t in tasks.my_tasks(db, auth)["tasks"]:
        needs.append({"kind": "task", "text": t["title"], "link": tasks.board_link(t["project_id"]),
                      "project_id": t["project_id"], "project_title": t["project_title"], "due_on": t["due_on"]})
    needs.sort(key=lambda n: (n["due_on"] is None, n["due_on"] or dt.date.max))
    return {"projects": projects, "needs_you": needs}
