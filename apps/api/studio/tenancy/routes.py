# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organisations (list, switch) and projects (list, create, read, update)."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from studio.auth import sessions
from studio.auth.routes import me
from studio.db import set_company
from studio.db.models import Project, ProjectMember
from studio.people.permissions import limited_to_own_projects
from studio.deps import Auth, AuthDep, DBDep, load_project, membership, not_found, require
from studio.schemas import Me, OrgOut, ProjectCreate, ProjectOut, ProjectPatch
from studio.tenancy.service import list_orgs
from studio.projects import activity

router = APIRouter(tags=["workspace"])

ProjectRead = Annotated[Auth, Depends(require("projects.view"))]
ProjectNew = Annotated[Auth, Depends(require("projects.create"))]
ProjectEdit = Annotated[Auth, Depends(require("projects.edit"))]


@router.get("/orgs", response_model=list[OrgOut])
def get_orgs(auth: AuthDep, db: DBDep) -> list[OrgOut]:
    """Every organisation the signed-in person belongs to."""
    return [OrgOut(**{k: o[k] for k in ("id", "name", "company_id", "company_name", "role")},
                   active=o["id"] == auth.org_id)
            for o in list_orgs(db, auth.user.id, restore=auth.company_id)]


@router.post("/orgs/{org_id}/activate", response_model=Me)
def activate_org(org_id: uuid.UUID, auth: AuthDep, db: DBDep) -> Me:
    """Work in another organisation: project lists and new projects use it from now on."""
    target = next((o for o in list_orgs(db, auth.user.id, restore=auth.company_id) if o["id"] == org_id), None)
    if target is None:
        raise not_found("Organisation not found.")
    set_company(db, target["company_id"])
    m = membership(db, auth.user.id, org_id)
    if m is None:
        raise not_found("Organisation not found.")
    sessions.set_active(db, auth.session.id, m.company_id, m.org_id)
    auth.company_id, auth.org_id, auth.role = m.company_id, m.org_id, m.role
    return me(db, auth)


@router.get("/projects", openapi_extra={"x-agent-tool": {"name": "list_projects", "kind": "read", "summary": "List the projects"}}, response_model=list[ProjectOut])
def list_projects(auth: ProjectRead, db: DBDep) -> list[Project]:
    """Projects of the active organisation, newest first. A client sees only the projects they hold
    a role on."""
    q = select(Project).where(Project.org_id == auth.org_id)
    if limited_to_own_projects(auth.role):
        q = q.join(ProjectMember, (ProjectMember.project_id == Project.id)
                   & (ProjectMember.user_id == auth.user.id))
    if auth.token_project_id is not None:  # a project-bound API token sees only its project
        q = q.where(Project.id == auth.token_project_id)
    return list(db.scalars(q.order_by(Project.created_at.desc())))


@router.post("/projects", openapi_extra={"x-agent-tool": {"name": "create_project", "kind": "write", "summary": "Create the project “{title}”"}}, status_code=status.HTTP_201_CREATED, response_model=ProjectOut)
def create_project(body: ProjectCreate, auth: ProjectNew, db: DBDep) -> Project:
    """A new project in the active organisation."""
    if auth.token_project_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This API token is bound to one project; it can't create projects.")
    title = body.title.strip()
    if not title:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Give the project a title.")
    project = Project(company_id=auth.company_id, org_id=auth.org_id, title=title,
                      kind=body.kind.strip() or "film", created_by=auth.user.id, due_on=body.due_on)
    db.add(project)
    db.flush()
    db.refresh(project)
    from studio.projects import activity, stages  # projects-and-board: the template's stages
    stages.create_stages(db, auth, project, body.template)
    activity.record(db, auth, project.id, "created", "project", project.id,
                    f"{auth.user.name} created the project “{project.title}”",
                    {"template": project.template_key})
    db.flush()
    return project


@router.get("/projects/{project_id}", openapi_extra={"x-agent-tool": {"name": "get_project", "kind": "read", "summary": "Open project {project_id}"}}, response_model=ProjectOut)
def get_project(project_id: uuid.UUID, auth: ProjectRead, db: DBDep) -> Project:
    return load_project(db, auth, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
@activity.logged
def update_project(project_id: uuid.UUID, body: ProjectPatch, auth: ProjectEdit, db: DBDep) -> Project:
    project = load_project(db, auth, project_id)
    if body.title is not None:
        if not body.title.strip():
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Give the project a title.")
        if body.title.strip() != project.title:
            activity.record(db, auth, project.id, "renamed", "project", project.id,
                            f"{auth.user.name} renamed the project “{project.title}” to “{body.title.strip()}”",
                            {"before": project.title, "after": body.title.strip()})
        project.title = body.title.strip()
    if "due_on" in body.model_fields_set and body.due_on != project.due_on:
        activity.record(db, auth, project.id, "changed", "project", project.id,
                        f"{auth.user.name} set the due date to {body.due_on or 'none'}",
                        {"due_on": [str(project.due_on) if project.due_on else None,
                                    str(body.due_on) if body.due_on else None]})
        project.due_on = body.due_on
    if body.kind is not None:
        project.kind = body.kind.strip()
    project.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return project
