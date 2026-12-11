# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes for templates, stages, gates and the activity log (design: "Endpoints")."""
from __future__ import annotations

import base64
import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Project, User
from studio.deps import Auth, DBDep, Forbidden, load_project, require
from studio.people.permissions import allows
from studio.projects import activity, gates, perms, stages
from studio.projects.errors import ApiError
from studio.projects.models import Activity, GatePass, ProjectStage
from studio.projects.schemas import (ActivityOut, ActivityPage, CheckSet, GateCheckOut, GatePassIn,
                                     GatePassOut, GateReopenIn, StageCreate, StageOut, StagePatch,
                                     StageReorder, TemplateCreate, TemplateOut, TemplatePatch)

router = APIRouter(tags=["projects"])

ProjectsCreate = Annotated[Auth, Depends(require("projects.create", project_param=None))]
TemplatesManage = Annotated[Auth, Depends(require(perms.TEMPLATES_MANAGE, project_param=None))]
ProjectView = Annotated[Auth, Depends(require("projects.view"))]
StagesEdit = Annotated[Auth, Depends(require(perms.STAGES_EDIT))]
ProjectsEdit = Annotated[Auth, Depends(require("projects.edit"))]
ContentEdit = Annotated[Auth, Depends(require("content.edit"))]
GatesApprove = Annotated[Auth, Depends(require(perms.GATES_APPROVE))]
ActivityView = Annotated[Auth, Depends(require(perms.ACTIVITY_VIEW))]


# --- templates -----------------------------------------------------------------------------------

@router.get("/project-templates", response_model=list[TemplateOut])
def list_templates(auth: ProjectsCreate, db: DBDep) -> list[dict]:
    """Built-in templates first, then the workspace's house templates."""
    return stages.list_templates(db)


@router.post("/project-templates", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
def save_template(body: TemplateCreate, auth: TemplatesManage, db: DBDep) -> dict:
    """Save a project's current stages as a house template for the workspace."""
    project = load_project(db, auth, body.project_id)
    return stages.house_out(stages.save_house_template(db, auth, project, body.name, body.description))


@router.patch("/project-templates/{template_id}", response_model=TemplateOut)
def update_template(template_id: str, body: TemplatePatch, auth: TemplatesManage, db: DBDep) -> dict:
    """Edit a house template (built-ins: 403). Projects made from it keep their own stages."""
    t = stages.get_house(db, template_id)
    return stages.house_out(stages.update_house_template(
        db, t, body.name, body.description,
        [s.model_dump() for s in body.stages] if body.stages is not None else None))


@router.delete("/project-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(template_id: str, auth: TemplatesManage, db: DBDep) -> Response:
    db.delete(stages.get_house(db, template_id))
    db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- stages --------------------------------------------------------------------------------------

def _names(db: DB, ids: set) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _pass_out(p: GatePass, names: dict) -> GatePassOut:
    return GatePassOut(id=p.id, passed_by=p.passed_by, passed_by_name=names.get(p.passed_by),
                       passed_at=p.passed_at, anyway=p.anyway, open_checks=p.open_checks or [],
                       reason=p.reason, approved_versions=p.approved_versions or {},
                       reopened_at=p.reopened_at, reopened_by=p.reopened_by,
                       reopened_by_name=names.get(p.reopened_by), reopen_reason=p.reopen_reason)


def stage_views(db: DB, auth: Auth, project: Project, only: uuid.UUID | None = None) -> list[StageOut]:
    """Every live stage with its gate state, checklist ticks, passes and lock, in order."""
    from studio.projects import registry
    live = stages.live_stages(db, project.id)
    all_passes = {s.id: gates.passes(db, s.id) for s in live if s.gate}
    latest = {sid: (ps[0] if ps else None) for sid, ps in all_passes.items()}
    ticks = {s.id: gates.checks(db, s) for s in live if s.checklist}
    names = _names(db, {s.approver_user_id for s in live}
                   | {p.passed_by for ps in all_passes.values() for p in ps}
                   | {p.reopened_by for ps in all_passes.values() for p in ps}
                   | {c.by for cs in ticks.values() for c in cs.values()})
    approve_ok = allows(auth.project_role or auth.role, perms.GATES_APPROVE)
    out = []
    for s in live:
        if only is not None and s.id != only:
            continue
        p = latest.get(s.id)
        earlier = [e for e in live if e.position < s.position and e.gate]
        blocker = max(earlier, key=lambda e: e.position) if earlier else None
        locked = blocker is not None and not gates.is_passed(latest.get(blocker.id))
        cs = ticks.get(s.id, {})
        look = gates.needs_look(db, project, s, p) if s.gate else []
        out.append(StageOut(
            id=s.id, kind=s.kind, name=s.name, position=s.position, gate=s.gate,
            approver_role=s.approver_role, approver_user_id=s.approver_user_id,
            approver_name=(names.get(s.approver_user_id) if s.approver_user_id
                           else gates.approver_label(db, s) if s.gate else None),
            checklist=list(s.checklist or []),
            checks=[GateCheckOut(idx=i, label=label, checked=bool(cs.get(i) and cs[i].checked),
                                 by=cs[i].by if i in cs else None, by_name=names.get(cs[i].by) if i in cs else None,
                                 at=cs[i].at if i in cs else None)
                    for i, label in enumerate(s.checklist or [])],
            state=("none" if not s.gate else "open" if not gates.is_passed(p)
                   else "needs_look" if look else "passed"),
            locked=locked, waiting_for=blocker.gate if locked else None, needs_look=look,
            unmet=registry.unmet(db, project, s.kind) if s.gate else [],
            passes=[_pass_out(x, names) for x in all_passes.get(s.id, [])],
            can_pass=bool(s.gate) and approve_ok and gates.can_approve(db, auth, project, s),
            task_count=stages.task_count(db, s.id),
        ))
    return out


def _one(db: DB, auth: Auth, project: Project, stage_id: uuid.UUID) -> StageOut:
    return stage_views(db, auth, project, only=stage_id)[0]


@router.get("/projects/{project_id}/stages", response_model=list[StageOut])
def list_stages(project_id: uuid.UUID, auth: ProjectView, db: DBDep) -> list[StageOut]:
    return stage_views(db, auth, load_project(db, auth, project_id))


@router.post("/projects/{project_id}/stages", response_model=StageOut, status_code=status.HTTP_201_CREATED)
@activity.logged
def add_stage(project_id: uuid.UUID, body: StageCreate, auth: StagesEdit, db: DBDep) -> StageOut:
    project = load_project(db, auth, project_id)
    s = stages.add_stage(db, auth, project, body.kind, body.name, body.gate, body.approver_role,
                         body.approver_user_id, body.after_stage_id)
    return _one(db, auth, project, s.id)


@router.patch("/projects/{project_id}/stages/{stage_id}", response_model=StageOut)
@activity.logged
def update_stage(project_id: uuid.UUID, stage_id: uuid.UUID, body: StagePatch, auth: ProjectsEdit,
                 db: DBDep) -> StageOut:
    """Rename (`projects.edit`), or change the gate or approver (`stages.edit`). The kind never changes."""
    project = load_project(db, auth, project_id)
    if set(body.model_fields_set) - {"name"} and not allows(auth.project_role or auth.role, perms.STAGES_EDIT):
        raise Forbidden(perms.STAGES_EDIT)
    s = stages.update_stage(db, auth, project, stages.get_stage(db, project, stage_id),
                            body.model_dump(exclude_unset=True))
    return _one(db, auth, project, s.id)


@router.post("/projects/{project_id}/stages/reorder", response_model=list[StageOut])
@activity.logged
def reorder_stages(project_id: uuid.UUID, body: StageReorder, auth: StagesEdit, db: DBDep) -> list[StageOut]:
    project = load_project(db, auth, project_id)
    stages.reorder(db, auth, project, body.stage_ids)
    return stage_views(db, auth, project)


@router.delete("/projects/{project_id}/stages/{stage_id}", status_code=status.HTTP_204_NO_CONTENT)
@activity.logged
def remove_stage(project_id: uuid.UUID, stage_id: uuid.UUID, auth: StagesEdit, db: DBDep,
                 move_tasks_to: uuid.UUID | None = None) -> Response:
    """Remove a stage (soft). A stage holding tasks or work needs `move_tasks_to` (409 otherwise)."""
    project = load_project(db, auth, project_id)
    stages.remove_stage(db, auth, project, stages.get_stage(db, project, stage_id), move_tasks_to)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- gates ---------------------------------------------------------------------------------------

@router.put("/projects/{project_id}/stages/{stage_id}/checks/{idx}", response_model=GateCheckOut)
@activity.logged
def set_check(project_id: uuid.UUID, stage_id: uuid.UUID, idx: int, body: CheckSet, auth: ContentEdit,
              db: DBDep) -> GateCheckOut:
    """Tick or untick one box of the stage's gate checklist."""
    project = load_project(db, auth, project_id)
    s = stages.get_stage(db, project, stage_id)
    c = gates.tick(db, auth, project, s, idx, body.checked)
    return GateCheckOut(idx=idx, label=s.checklist[idx], checked=c.checked, by=c.by, by_name=auth.user.name, at=c.at)


@router.post("/projects/{project_id}/stages/{stage_id}/pass", response_model=StageOut)
@activity.logged
def pass_gate(project_id: uuid.UUID, stage_id: uuid.UUID, body: GatePassIn, auth: GatesApprove,
              db: DBDep) -> StageOut:
    """Pass the stage's gate: approver or owner only; open boxes need `anyway` and a reason."""
    project = load_project(db, auth, project_id)
    s = stages.get_stage(db, project, stage_id)
    gates.pass_gate(db, auth, project, s, body.anyway, body.reason)
    return _one(db, auth, project, s.id)


@router.post("/projects/{project_id}/stages/{stage_id}/reopen", response_model=StageOut)
@activity.logged
def reopen_gate(project_id: uuid.UUID, stage_id: uuid.UUID, body: GateReopenIn, auth: GatesApprove,
                db: DBDep) -> StageOut:
    """Reopen a passed gate: later stages refuse new work until it passes again; nothing is deleted."""
    project = load_project(db, auth, project_id)
    s = stages.get_stage(db, project, stage_id)
    gates.reopen_gate(db, auth, project, s, body.reason)
    return _one(db, auth, project, s.id)


# --- activity ------------------------------------------------------------------------------------

def _cursor(at: dt.datetime, id_: int) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{id_}".encode()).decode()


def _parse_cursor(cursor: str) -> tuple[dt.datetime, int]:
    try:
        at, id_ = base64.urlsafe_b64decode(cursor.encode()).decode().rsplit("|", 1)
        return dt.datetime.fromisoformat(at), int(id_)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(422, "bad_cursor", "Unknown cursor.") from None


@router.get("/projects/{project_id}/activity", response_model=ActivityPage)
def list_activity(project_id: uuid.UUID, auth: ActivityView, db: DBDep,
                  actor_id: uuid.UUID | None = None, item_type: str | None = None, item_id: str | None = None,
                  since: dt.datetime | None = None, until: dt.datetime | None = None,
                  cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> ActivityPage:
    """The project's activity, newest first, filtered by person, item and date range, keyset-paged."""
    project = load_project(db, auth, project_id)
    q = select(Activity).where(Activity.project_id == project.id)
    if actor_id:
        q = q.where(Activity.actor_id == actor_id)
    if item_type:
        q = q.where(Activity.item_type == item_type)
    if item_id:
        q = q.where(Activity.item_id == item_id)
    if since:
        q = q.where(Activity.at >= since)
    if until:
        q = q.where(Activity.at < until)
    if cursor:
        at, id_ = _parse_cursor(cursor)
        q = q.where((Activity.at < at) | ((Activity.at == at) & (Activity.id < id_)))
    rows = list(db.scalars(q.order_by(Activity.at.desc(), Activity.id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    names = _names(db, {r.actor_id for r in rows})
    links = activity.resolve_links(db, project, rows)
    items = []
    for r in rows:
        title, url, removed = links.get((r.item_type, r.item_id), (None, None, False))
        items.append(ActivityOut(id=r.id, at=r.at, actor_id=r.actor_id, actor_name=names.get(r.actor_id),
                                 via=r.via, verb=r.verb, item_type=r.item_type, item_id=r.item_id,
                                 summary=r.summary, item_url=url, item_title=title, item_removed=removed))
    return ActivityPage(items=items, next_cursor=_cursor(rows[-1].at, rows[-1].id) if more and rows else None)
