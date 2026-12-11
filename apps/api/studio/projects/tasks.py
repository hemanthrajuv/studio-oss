# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tasks on a project's board: create, edit, assign, move, change status, soft delete, and My tasks.

A task sits in one stage column at a numeric `position` (positions.py). It is "blocked" while the
nearest earlier gate of its stage has not passed (`gates.blocking_stage`); a blocked task can be created
and moved but cannot be started, sent for review or finished (409 `gate_closed`). Every change is
written to the activity log in the same transaction.

Assigning: anyone who may edit tasks may take a task themselves; giving it to someone else (or taking
it away from them) needs `tasks.assign`. The assignee must be able to see the project. The assignee may
change the status of their own task with only `projects.view`.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Date, ForeignKey, Numeric, Text, select, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session as DB

from studio.db.models import NOW, Base, Membership, Project, ProjectMember, User
from studio.deps import Auth, AuthDep, DBDep, Forbidden, load_project, not_found, require
from studio.people.item_types import ITEM_TYPES, item_exists
from studio.people.permissions import LEADS, MAKERS, allows, limited_to_own_projects, register
from studio.projects import activity, gates, notifications, positions
from studio.projects.errors import ApiError
from studio.projects.models import GatePass, ProjectStage
from studio.projects.stages import is_solo, live_stages

TASKS_EDIT = register("tasks.edit", MAKERS, "Create, edit, move and delete tasks.")
TASKS_ASSIGN = register("tasks.assign", LEADS, "Give a task to someone else or take it away.")

STATUSES = ("todo", "doing", "review", "done")
STARTED = ("doing", "review", "done")  # statuses a blocked task cannot take
STATUS_WORDS = {"todo": "to do", "doing": "in progress", "review": "in review", "done": "done"}


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    stage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'todo'"))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    due_on: Mapped[dt.date | None] = mapped_column(Date)
    link_type: Mapped[str | None] = mapped_column(Text)
    link_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    position: Mapped[Decimal] = mapped_column(Numeric)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    done_at: Mapped[dt.datetime | None]
    deleted_at: Mapped[dt.datetime | None]


# --- shapes --------------------------------------------------------------------------------------

Status = Literal["todo", "doing", "review", "done"]


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    stage_id: uuid.UUID
    notes: str = Field(default="", max_length=10_000)
    assignee_id: uuid.UUID | None = None
    due_on: dt.date | None = None
    link_type: str | None = None
    link_id: uuid.UUID | None = None


class TaskPatch(BaseModel):
    """Only the fields sent change; send `assignee_id: null` to unassign, `link_type: null` to unlink."""
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=10_000)
    status: Status | None = None
    assignee_id: uuid.UUID | None = None
    due_on: dt.date | None = None
    link_type: str | None = None
    link_id: uuid.UUID | None = None


class TaskMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage_id: uuid.UUID
    before_id: uuid.UUID | None = Field(default=None, description="The task that ends up directly above.")
    after_id: uuid.UUID | None = Field(default=None, description="The task that ends up directly below.")


class TaskOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    stage_id: uuid.UUID
    title: str
    notes: str
    status: Status
    assignee_id: uuid.UUID | None
    assignee_name: str | None
    due_on: dt.date | None
    link_type: str | None
    link_id: uuid.UUID | None
    link_title: str | None
    link_url: str | None
    position: float
    blocked: bool
    blocked_by: str | None = Field(description='Display name of the closed gate ("Gate B"), or null.')
    created_by: uuid.UUID | None
    created_at: dt.datetime
    updated_at: dt.datetime
    done_at: dt.datetime | None


class MyTaskOut(TaskOut):
    project_title: str


class MyGateOut(BaseModel):
    project_id: uuid.UUID
    project_title: str
    stage_id: uuid.UUID
    stage_name: str
    gate: str
    due_on: dt.date | None


class MyTasksOut(BaseModel):
    tasks: list[MyTaskOut]
    gates: list[MyGateOut]


# --- helpers -------------------------------------------------------------------------------------

def board_link(project_id: uuid.UUID) -> str:
    return f"/p/{project_id}/board"


def blockers(db: DB, project_id: uuid.UUID) -> dict[uuid.UUID, ProjectStage | None]:
    """For each live stage of a project, the closed gate blocking work in it (or None)."""
    stages = live_stages(db, project_id)
    latest: dict[uuid.UUID, GatePass | None] = {s.id: gates.latest_pass(db, s.id) for s in stages if s.gate}
    return {s.id: gates.blocking_stage(stages, s.kind, latest) for s in stages}


def _names(db: DB, ids) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _links(db: DB, project: Project, tasks: list[Task]) -> dict:
    rows = [SimpleNamespace(item_type=t.link_type, item_id=str(t.link_id)) for t in tasks if t.link_type]
    return activity.resolve_links(db, project, rows) if rows else {}


def outs(db: DB, project: Project, tasks: list[Task], *, blocked: dict | None = None) -> list[dict]:
    blocked = blockers(db, project.id) if blocked is None else blocked
    names = _names(db, [t.assignee_id for t in tasks])
    links = _links(db, project, tasks)
    out = []
    for t in tasks:
        blocker = blocked.get(t.stage_id)
        title, url, _removed = links.get((t.link_type, str(t.link_id)), (None, None, False))
        out.append(dict(
            id=t.id, project_id=t.project_id, stage_id=t.stage_id, title=t.title, notes=t.notes,
            status=t.status, assignee_id=t.assignee_id, assignee_name=names.get(t.assignee_id),
            due_on=t.due_on, link_type=t.link_type, link_id=t.link_id, link_title=title, link_url=url,
            position=float(t.position), blocked=blocker is not None and t.status != "done",
            blocked_by=blocker.gate if blocker is not None and t.status != "done" else None,
            created_by=t.created_by, created_at=t.created_at, updated_at=t.updated_at, done_at=t.done_at))
    return out


def out(db: DB, project: Project, t: Task) -> dict:
    return outs(db, project, [t])[0]


def column(db: DB, stage_id: uuid.UUID, *, without: uuid.UUID | None = None) -> list[Task]:
    q = select(Task).where(Task.stage_id == stage_id, Task.deleted_at.is_(None))
    if without is not None:
        q = q.where(Task.id != without)
    return list(db.scalars(q.order_by(Task.position, Task.created_at)))


def can_view_project(db: DB, project: Project, user_id: uuid.UUID) -> bool:
    """Whether `user_id` may see `project`: a member of its organisation, and, for a client, holding a
    role on the project."""
    m = db.get(Membership, (project.org_id, user_id))
    if m is None:
        return False
    return not limited_to_own_projects(m.role) or db.get(ProjectMember, (project.id, user_id)) is not None


def _stage(db: DB, project: Project, stage_id: uuid.UUID) -> ProjectStage:
    s = db.get(ProjectStage, stage_id)
    if s is None or s.project_id != project.id or s.removed_at is not None:
        raise ApiError(422, "no_such_stage", "That stage is not in this project.")
    return s


def _check_link(db: DB, project: Project, link_type: str | None, link_id: uuid.UUID | None) -> None:
    if (link_type is None) != (link_id is None):
        raise ApiError(422, "bad_link", "A linked item needs both link_type and link_id.")
    if link_type is None:
        return
    if link_type not in ITEM_TYPES:
        raise ApiError(422, "bad_link", f"Items of type {link_type!r} can't be linked.")
    if not item_exists(db, link_type, project.id, link_id):
        raise ApiError(422, "bad_link", f"There is no {link_type} {link_id} in this project.")


def _check_assignee(db: DB, auth: Auth, project: Project, old: uuid.UUID | None, new: uuid.UUID | None) -> None:
    if new == old:
        return
    me = auth.user_id
    if not allows(auth.project_role, TASKS_ASSIGN):
        # Without tasks.assign: take an unassigned task yourself, or let go of your own.
        if not ((new == me and old is None) or (new is None and old == me)):
            raise Forbidden(TASKS_ASSIGN)
        if new == me and not allows(auth.project_role, TASKS_EDIT):
            raise Forbidden(TASKS_EDIT)
    if new is not None and not can_view_project(db, project, new):
        raise ApiError(422, "bad_assignee", "That person can't see this project, so they can't take the task.")


def _notify_assigned(db: DB, auth: Auth, project: Project, t: Task) -> None:
    if t.assignee_id is None or t.assignee_id == auth.user_id:
        return
    due = f", due {t.due_on:%d %b}" if t.due_on else ""
    msg = f"{auth.user.name} assigned you “{t.title}” in {project.title}{due}"
    notifications.notify(db, project.company_id, t.assignee_id, "task_assigned", msg,
                         link=board_link(project.id), project_id=project.id)
    notifications.email(db, project.company_id, t.assignee_id, f"New task: {t.title}",
                        msg + ".", link=board_link(project.id), created_by=auth.user_id,
                        project_id=project.id)


def _notify_done(db: DB, auth: Auth, project: Project, t: Task) -> None:
    for who in dict.fromkeys([t.assigned_by, t.created_by]):
        if who is None or who == auth.user_id or not can_view_project(db, project, who):
            continue
        notifications.notify(db, project.company_id, who, "task_done",
                             f"{auth.user.name} finished “{t.title}” in {project.title}",
                             link=board_link(project.id), project_id=project.id)


def _require_unblocked(db: DB, t: Task) -> None:
    blocker = blockers(db, t.project_id).get(t.stage_id)
    if blocker is not None:
        raise gates.GateClosed(blocker)


def _set_status(db: DB, auth: Auth, project: Project, t: Task, new: str) -> None:
    if new == t.status:
        return
    if new in STARTED:
        _require_unblocked(db, t)
    t.status = new
    t.done_at = dt.datetime.now(dt.UTC) if new == "done" else None
    activity.record(db, auth, project.id, "status", "task", t.id,
                    f"{auth.user.name} marked “{t.title}” {STATUS_WORDS[new]}", {"status": new})
    if new == "done":
        _notify_done(db, auth, project, t)


def _assign(db: DB, auth: Auth, project: Project, t: Task, new: uuid.UUID | None) -> None:
    if new == t.assignee_id:
        return
    t.assignee_id, t.assigned_by = new, (auth.user_id if new is not None else None)
    name = _names(db, [new]).get(new) if new else None
    activity.record(db, auth, project.id, "assigned" if new else "unassigned", "task", t.id,
                    f"{auth.user.name} assigned “{t.title}” to {name}" if new
                    else f"{auth.user.name} unassigned “{t.title}”",
                    {"assignee_id": str(new) if new else None})
    _notify_assigned(db, auth, project, t)


def _task(db: DB, auth: Auth, task_id: uuid.UUID) -> tuple[Task, Project]:
    """The task and its project (404 if either can't be seen); sets the effective project role."""
    t = db.get(Task, task_id)
    if t is None or t.deleted_at is not None:
        raise not_found("Task not found.")
    return t, load_project(db, auth, t.project_id)


# --- link registration ---------------------------------------------------------------------------

@activity.register_link("task")
def _task_links(db: DB, project, ids):
    ids = [i for i in activity._uuids(ids)]
    rows = db.scalars(select(Task).where(Task.project_id == project.id, Task.id.in_(ids))) if ids else []
    return {str(t.id): (t.title, board_link(project.id), t.deleted_at is not None) for t in rows}


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(tags=["tasks"])

ProjectView = Annotated[Auth, Depends(require("projects.view"))]
TasksEdit = Annotated[Auth, Depends(require(TASKS_EDIT))]
ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(TASKS_EDIT, project_param=None, project_from_item=True))]


def _logged(fn):
    """Mark a mutating route as writing activity (pb1's coverage test), when that marker exists."""
    mark = getattr(activity, "logged", None)
    return mark(fn) if callable(mark) else fn


@router.get("/projects/{project_id}/tasks", openapi_extra={"x-agent-tool": {"name": "list_tasks", "kind": "read", "summary": "List the project's tasks"}}, response_model=list[TaskOut])
def list_tasks(project_id: uuid.UUID, auth: ProjectView, db: DBDep) -> list[dict]:
    """The board: every live task by stage column and position. Clients see only tasks given to them."""
    project = load_project(db, auth, project_id)
    q = select(Task).where(Task.project_id == project.id, Task.deleted_at.is_(None))
    if limited_to_own_projects(auth.project_role):
        q = q.where(Task.assignee_id == auth.user_id)
    return outs(db, project, list(db.scalars(q.order_by(Task.stage_id, Task.position, Task.created_at))))


@router.post("/projects/{project_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
@_logged
def create_task(project_id: uuid.UUID, body: TaskCreate, auth: TasksEdit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    stage = _stage(db, project, body.stage_id)
    _check_link(db, project, body.link_type, body.link_id)
    _check_assignee(db, auth, project, None, body.assignee_id)
    col = column(db, stage.id)
    pos, renumbered = positions.place([(c.id, c.position) for c in col], len(col))
    for c in col:
        if c.id in renumbered:
            c.position = renumbered[c.id]
    t = Task(company_id=project.company_id, project_id=project.id, stage_id=stage.id, title=body.title.strip(),
             notes=body.notes, due_on=body.due_on, link_type=body.link_type, link_id=body.link_id,
             position=pos, created_by=auth.user_id)
    db.add(t)
    db.flush()
    db.refresh(t)
    activity.record(db, auth, project.id, "created", "task", t.id,
                    f"{auth.user.name} added “{t.title}” to {stage.name}", {"stage": stage.name})
    _assign(db, auth, project, t, body.assignee_id)
    db.flush()
    return out(db, project, t)


@router.patch("/tasks/{task_id}", response_model=TaskOut)
@_logged
def update_task(task_id: uuid.UUID, body: TaskPatch, auth: ItemView, db: DBDep) -> dict:
    t, project = _task(db, auth, task_id)
    sent = body.model_fields_set
    own_status_only = sent <= {"status"} and t.assignee_id == auth.user_id
    if not own_status_only and not allows(auth.project_role, TASKS_EDIT):
        raise Forbidden(TASKS_EDIT)
    if "assignee_id" in sent:
        _check_assignee(db, auth, project, t.assignee_id, body.assignee_id)
    if {"link_type", "link_id"} & sent:
        lt = body.link_type if "link_type" in sent else t.link_type
        li = body.link_id if "link_id" in sent else t.link_id
        if "link_type" in sent and lt is None and "link_id" not in sent:
            li = None
        _check_link(db, project, lt, li)
        t.link_type, t.link_id = lt, li
    changed = []
    for field in ("title", "notes", "due_on"):
        if field in sent and (field == "due_on" or getattr(body, field) is not None):
            value = getattr(body, field).strip() if field == "title" else getattr(body, field)
            if value != getattr(t, field):
                setattr(t, field, value)
                changed.append(field)
    if changed or {"link_type", "link_id"} & sent:
        activity.record(db, auth, project.id, "edited", "task", t.id,
                        f"{auth.user.name} edited “{t.title}”", {"fields": changed})
    if "assignee_id" in sent:
        _assign(db, auth, project, t, body.assignee_id)
    if "status" in sent and body.status is not None:
        _set_status(db, auth, project, t, body.status)
    t.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return out(db, project, t)


@router.post("/tasks/{task_id}/move", openapi_extra={"x-agent-tool": {"name": "move_task", "kind": "write", "summary": "Move task {task_id} to stage {stage_id}"}}, response_model=TaskOut)
@_logged
def move_task(task_id: uuid.UUID, body: TaskMove, auth: ItemEdit, db: DBDep) -> dict:
    """Put a task in a stage column between two neighbours (both null: at the bottom)."""
    t, project = _task(db, auth, task_id)
    if not allows(auth.project_role, TASKS_EDIT):
        raise Forbidden(TASKS_EDIT)
    stage = _stage(db, project, body.stage_id)
    col = column(db, stage.id, without=t.id)
    ids = [c.id for c in col]
    if body.before_id is not None and body.before_id in ids:
        index = ids.index(body.before_id) + 1
    elif body.after_id is not None and body.after_id in ids:
        index = ids.index(body.after_id)
    elif body.before_id is None and body.after_id is None:
        index = len(col)
    else:
        raise ApiError(422, "bad_neighbour", "The neighbouring task is not in that column.")
    pos, renumbered = positions.place([(c.id, c.position) for c in col], index)
    for c in col:
        if c.id in renumbered:
            c.position = renumbered[c.id]
    moved_stage = t.stage_id != stage.id
    t.stage_id, t.position, t.updated_at = stage.id, pos, dt.datetime.now(dt.UTC)
    if moved_stage:
        activity.record(db, auth, project.id, "moved", "task", t.id,
                        f"{auth.user.name} moved “{t.title}” to {stage.name}", {"stage": stage.name})
    db.flush()
    return out(db, project, t)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
@_logged
def delete_task(task_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> Response:
    t, project = _task(db, auth, task_id)
    if not allows(auth.project_role, TASKS_EDIT):
        raise Forbidden(TASKS_EDIT)
    t.deleted_at = dt.datetime.now(dt.UTC)
    activity.record(db, auth, project.id, "deleted", "task", t.id, f"{auth.user.name} deleted “{t.title}”")
    db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- My tasks ------------------------------------------------------------------------------------

def _project_role(db: DB, auth: Auth, project: Project) -> str | None:
    pm = db.get(ProjectMember, (project.id, auth.user_id))
    if pm is not None:
        return pm.role
    return None if limited_to_own_projects(auth.role) else auth.role


def my_gates(db: DB, auth: Auth, projects: list[Project]) -> list[dict]:
    """Per project, its current gate (the first gated stage not passed) when this person can pass it
    and nothing it requires is missing."""
    from studio.projects import registry
    found = []
    for project in projects:
        role = _project_role(db, auth, project)
        if role is None or not allows(role, "gates.approve"):
            continue
        as_here = dataclasses.replace(auth, project_id=project.id, project_role=role)
        for s in live_stages(db, project.id):
            if not s.gate or gates.is_passed(gates.latest_pass(db, s.id)):
                continue
            if gates.can_approve(db, as_here, project, s) and not registry.unmet(db, project, s.kind):
                found.append(dict(project_id=project.id, project_title=project.title, stage_id=s.id,
                                  stage_name=s.name, gate=s.gate, due_on=getattr(project, "due_on", None)))
            break
    return found


def my_tasks(db: DB, auth: Auth) -> dict[str, Any]:
    projects = {p.id: p for p in db.scalars(select(Project).where(Project.org_id == auth.org_id))}
    projects = {pid: p for pid, p in projects.items() if _project_role(db, auth, p) is not None}
    mine = Task.assignee_id == auth.user_id
    if auth.org_id is not None and is_solo(db, auth.org_id):
        mine = mine | ((Task.assignee_id.is_(None)) & (Task.created_by == auth.user_id))
    rows = list(db.scalars(select(Task).where(mine, Task.deleted_at.is_(None), Task.status != "done",
                                              Task.project_id.in_(list(projects)))))
    rows.sort(key=lambda t: (t.due_on is None, t.due_on or dt.date.max, t.created_at))
    tasks = []
    by_project: dict[uuid.UUID, list[Task]] = {}
    for t in rows:
        by_project.setdefault(t.project_id, []).append(t)
    shaped = {}
    for pid, ts in by_project.items():
        for o in outs(db, projects[pid], ts):
            shaped[o["id"]] = {**o, "project_title": projects[pid].title}
    tasks = [shaped[t.id] for t in rows]
    return {"tasks": tasks, "gates": my_gates(db, auth, sorted(projects.values(), key=lambda p: p.created_at))}


@router.get("/me/tasks", response_model=MyTasksOut)
def get_my_tasks(auth: AuthDep, db: DBDep) -> dict:
    """Open tasks given to me (solo: also my unassigned ones) across the active workspace, earliest due
    first and undated last, plus gates waiting for my approval."""
    if auth.org_id is None:
        return {"tasks": [], "gates": []}
    return my_tasks(db, auth)
