# SPDX-License-Identifier: AGPL-3.0-or-later
"""Templates and a project's own stages: create from a template, edit, reorder, soft-remove.

A project copies its template's stages (and the current per-kind checklists) when it is created, so
later template or checklist changes never reach a running project. Removal is a soft delete
(`removed_at`) so gate passes and activity keep resolving.
"""
from __future__ import annotations

import datetime as dt
import uuid

from fastapi import status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.db.models import Membership, Project
from studio.projects import activity, catalog
from studio.projects.errors import ApiError
from studio.projects.models import ProjectStage, ProjectTemplate

# --- templates -----------------------------------------------------------------------------------


def _flat(stage: dict) -> dict:
    """Template stage {kind, name, gate, approver: {role|user_id}} → API shape with flat approver."""
    a = stage.get("approver") or {}
    return {"kind": stage["kind"], "name": stage["name"], "gate": stage.get("gate"),
            "approver_role": a.get("role"), "approver_user_id": a.get("user_id")}


def _nested(stage: dict) -> dict:
    approver = None
    if stage.get("approver_user_id"):
        approver = {"user_id": str(stage["approver_user_id"])}
    elif stage.get("approver_role"):
        approver = {"role": stage["approver_role"]}
    return {"kind": stage["kind"], "name": stage["name"], "gate": stage.get("gate"), "approver": approver}


def builtin_out(t: dict) -> dict:
    return {"id": t["key"], "name": t["name"], "description": t["description"], "builtin": True,
            "settings": t["settings"], "stages": [_flat(s) for s in t["stages"]]}


def house_out(t: ProjectTemplate) -> dict:
    return {"id": str(t.id), "name": t.name, "description": t.description, "builtin": False,
            "settings": t.settings or {}, "stages": [_flat(s) for s in t.stages]}


def list_templates(db: DB) -> list[dict]:
    """Built-ins first, then the workspace's house templates by name (row-level security scopes them)."""
    house = db.scalars(select(ProjectTemplate).order_by(func.lower(ProjectTemplate.name)))
    return [builtin_out(t) for t in catalog.builtin_templates().values()] + [house_out(t) for t in house]


def get_house(db: DB, template_id: str) -> ProjectTemplate:
    if template_id in catalog.builtin_templates():
        raise ApiError(status.HTTP_403_FORBIDDEN, "builtin_template", "Built-in templates cannot be changed.")
    try:
        t = db.get(ProjectTemplate, uuid.UUID(template_id))
    except ValueError:
        t = None
    if t is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "Template not found.")
    return t


def resolve(db: DB, template_id: str | None) -> tuple[str, dict]:
    """(template_key to record on the project, validated template) for a template id; default short film."""
    key = template_id or catalog.DEFAULT_TEMPLATE
    built = catalog.builtin_templates()
    if key in built:
        return key, built[key]
    try:
        t = db.get(ProjectTemplate, uuid.UUID(key))
    except ValueError:
        t = None
    if t is None:
        raise ApiError(422, "unknown_template", f"Unknown template {key!r}.")
    return str(t.id), {"key": str(t.id), "name": t.name, "settings": t.settings or {},
                       "stages": catalog.validate_stages(t.stages)}


def is_solo(db: DB, org_id: uuid.UUID) -> bool:
    """One member and no pending invitation (people-and-roles' team mode, false)."""
    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org_id))
    if members != 1:
        return False
    if db.scalar(text("select to_regclass('invitations') is not null")):
        pending = db.scalar(text("select count(*) from invitations where org_id = :o and revoked_at is null "
                                 "and expires_at > now() and uses < max_uses"), {"o": org_id})
        return not pending
    return True


def create_stages(db: DB, auth, project: Project, template_id: str | None) -> list[ProjectStage]:
    """Copy a template's stages and current checklists into a new project. In a solo workspace the
    creator is every gate's approver."""
    key, t = resolve(db, template_id)
    solo = is_solo(db, project.org_id)
    out = []
    for i, s in enumerate(t["stages"]):
        a = s.get("approver") or {}
        gated = bool(s.get("gate"))
        stage = ProjectStage(
            company_id=project.company_id, project_id=project.id, kind=s["kind"], name=s["name"], position=i,
            gate=s.get("gate"),
            approver_role=None if (solo and gated) else a.get("role"),
            approver_user_id=auth.user_id if (solo and gated) else (uuid.UUID(a["user_id"]) if a.get("user_id") else None),
            checklist=catalog.load_checklist(s["kind"]) if gated else [],
        )
        db.add(stage)
        out.append(stage)
    project.template_key = key
    project.settings = dict(t.get("settings") or {})
    db.flush()
    return out


def save_house_template(db: DB, auth, project: Project, name: str, description: str | None) -> ProjectTemplate:
    stages = [_nested({"kind": s.kind, "name": s.name, "gate": s.gate, "approver_role": s.approver_role,
                       "approver_user_id": s.approver_user_id}) for s in live_stages(db, project.id)]
    t = ProjectTemplate(company_id=project.company_id, name=name.strip(), description=(description or "").strip(),
                        stages=catalog.validate_stages(stages), settings=project.settings or {},
                        created_by=auth.user_id)
    db.add(t)
    db.flush()
    db.refresh(t)
    activity.record(db, auth, project.id, "saved_template", "project", project.id,
                    f"{auth.user.name} saved this project's stages as the template “{t.name}”",
                    {"template_id": str(t.id)})
    return t


def update_house_template(db: DB, t: ProjectTemplate, name: str | None, description: str | None,
                          stages: list[dict] | None) -> ProjectTemplate:
    if name is not None:
        t.name = name.strip()
    if description is not None:
        t.description = description.strip()
    if stages is not None:
        try:
            t.stages = catalog.validate_stages([_nested(s) for s in stages])
        except catalog.TemplateError as e:
            raise ApiError(422, "invalid_template", str(e)) from None
    t.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return t


# --- a project's stages --------------------------------------------------------------------------


def live_stages(db: DB, project_id: uuid.UUID) -> list[ProjectStage]:
    return list(db.scalars(select(ProjectStage).where(ProjectStage.project_id == project_id,
                                                      ProjectStage.removed_at.is_(None))
                           .order_by(ProjectStage.position, ProjectStage.created_at)))


def get_stage(db: DB, project: Project, stage_id: uuid.UUID) -> ProjectStage:
    s = db.get(ProjectStage, stage_id)
    if s is None or s.project_id != project.id or s.removed_at is not None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "Stage not found.")
    return s


def _renumber(stages: list[ProjectStage]) -> None:
    for i, s in enumerate(stages):
        s.position = i


def check_approver_user(db: DB, project: Project, user_id: uuid.UUID | None) -> None:
    if user_id is not None and db.get(Membership, (project.org_id, user_id)) is None:
        raise ApiError(422, "not_a_member",
                       "The approver must be a member of this workspace.")


def add_stage(db: DB, auth, project: Project, kind: str, name: str, gate: str | None,
              approver_role: str | None, approver_user_id: uuid.UUID | None,
              after_stage_id: uuid.UUID | None) -> ProjectStage:
    stages = live_stages(db, project.id)
    if after_stage_id is None:
        at = 0
    else:
        at = next((i + 1 for i, s in enumerate(stages) if s.id == after_stage_id), None)
        if at is None:
            raise ApiError(422, "unknown_stage", "after_stage_id is not a stage of this project.")
    check_approver_user(db, project, approver_user_id)
    if gate and not (approver_role or approver_user_id):
        if is_solo(db, project.org_id):
            approver_user_id = auth.user_id
        else:
            raise ApiError(422, "approver_required", "A stage with a gate needs an approver.")
    stage = ProjectStage(company_id=project.company_id, project_id=project.id, kind=kind, name=name.strip(),
                         position=at, gate=gate, approver_role=None if approver_user_id else approver_role,
                         approver_user_id=approver_user_id,
                         checklist=catalog.load_checklist(kind) if gate else [])
    db.add(stage)
    stages.insert(at, stage)
    _renumber(stages)
    db.flush()
    activity.record(db, auth, project.id, "added", "stage", stage.id,
                    f"{auth.user.name} added the stage {stage.name}", {"kind": kind, "position": at})
    return stage


def update_stage(db: DB, auth, project: Project, stage: ProjectStage, fields: dict) -> ProjectStage:
    changes = {}
    if fields.get("name") is not None and fields["name"].strip() != stage.name:
        changes["name"] = [stage.name, fields["name"].strip()]
        stage.name = fields["name"].strip()
    if "gate" in fields and fields["gate"] != stage.gate:
        changes["gate"] = [stage.gate, fields["gate"]]
        stage.gate = fields["gate"]
        if stage.gate and not stage.checklist:
            stage.checklist = catalog.load_checklist(stage.kind)
    if "approver_user_id" in fields or "approver_role" in fields:
        uid, role = fields.get("approver_user_id"), fields.get("approver_role")
        check_approver_user(db, project, uid)
        new = (None if uid else role, uid)
        if new != (stage.approver_role, stage.approver_user_id):
            changes["approver"] = [{"role": stage.approver_role, "user_id": str(stage.approver_user_id or "") or None},
                                   {"role": new[0], "user_id": str(uid) if uid else None}]
            stage.approver_role, stage.approver_user_id = new
    if stage.gate and not (stage.approver_role or stage.approver_user_id):
        raise ApiError(422, "approver_required", "A stage with a gate needs an approver.")
    db.flush()
    if changes:
        if list(changes) == ["name"]:
            summary = f"{auth.user.name} renamed {changes['name'][0]} to {changes['name'][1]}"
            verb = "renamed"
        else:
            summary = f"{auth.user.name} changed the stage {stage.name} ({', '.join(changes)})"
            verb = "changed"
        activity.record(db, auth, project.id, verb, "stage", stage.id, summary, {"changes": changes})
    return stage


def reorder(db: DB, auth, project: Project, stage_ids: list[uuid.UUID]) -> list[ProjectStage]:
    stages = live_stages(db, project.id)
    by_id = {s.id: s for s in stages}
    if len(stage_ids) != len(stages) or set(stage_ids) != set(by_id):
        raise ApiError(422, "bad_order",
                       "stage_ids must list every stage of the project exactly once.")
    ordered = [by_id[i] for i in stage_ids]
    before = [s.name for s in stages]
    _renumber(ordered)
    db.flush()
    activity.record(db, auth, project.id, "reordered", "stage", None,
                    f"{auth.user.name} reordered the stages", {"before": before, "after": [s.name for s in ordered]})
    return ordered


def task_count(db: DB, stage_id: uuid.UUID) -> int:
    if not db.scalar(text("select to_regclass('tasks') is not null")):
        return 0
    return db.scalar(text("select count(*) from tasks where stage_id = :s and deleted_at is null"),
                     {"s": stage_id}) or 0


def remove_stage(db: DB, auth, project: Project, stage: ProjectStage, move_tasks_to: uuid.UUID | None) -> None:
    from studio.projects import registry
    tasks = task_count(db, stage.id)
    items = registry.items_in(db, project, stage.kind)
    if (tasks or items) and move_tasks_to is None:
        what = ([f"{tasks} task{'s' if tasks != 1 else ''}"] if tasks else []) + items
        raise ApiError(status.HTTP_409_CONFLICT, "stage_not_empty",
                       f"{stage.name} holds {', '.join(what)}. Choose a stage to move the tasks to.",
                       tasks=tasks, items=items)
    if move_tasks_to is not None:
        target = get_stage(db, project, move_tasks_to)
        if target.id == stage.id:
            raise ApiError(422, "bad_target", "Move the tasks to another stage.")
        if tasks:
            db.execute(text("update tasks set stage_id = :t, updated_at = now() "
                            "where stage_id = :s and deleted_at is null"), {"t": target.id, "s": stage.id})
    stage.removed_at = dt.datetime.now(dt.UTC)
    rest = [s for s in live_stages(db, project.id) if s.id != stage.id]
    _renumber(rest)
    db.flush()
    summary = f"{auth.user.name} removed the stage {stage.name}"
    if move_tasks_to is not None and tasks:
        summary += f" and moved {tasks} task(s) to {target.name}"
    activity.record(db, auth, project.id, "removed", "stage", stage.id, summary,
                    {"tasks_moved": tasks, "move_tasks_to": str(move_tasks_to) if move_tasks_to else None})
