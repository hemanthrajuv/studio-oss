# SPDX-License-Identifier: AGPL-3.0-or-later
"""Members of the workspace, members of a project, and what the signed-in person may do."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DB

from studio.db.models import Company, Membership, Project, ProjectMember, User
from studio.deps import Auth, AuthDep, DBDep, Forbidden, load_project, not_found, project_access, require
from studio.people import permissions as perms
from studio.people import shares
from studio.projects import activity
from studio.people.permissions import Role, allows
from studio.people.schemas import (MemberOut, MemberProject, MyPermissions, ProjectMemberAdd,
                                   ProjectMemberOut, RoleChange, WorkspaceRename)
from studio.schemas import Me

router = APIRouter(tags=["people"])

MembersView = Annotated[Auth, Depends(require("members.view"))]
MembersManage = Annotated[Auth, Depends(require("members.manage"))]
WorkspaceManage = Annotated[Auth, Depends(require("workspace.manage"))]

LAST_OWNER = "This workspace needs an owner. Make someone else an owner first."


def _owner_count(db: DB, org_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(Membership)
                     .where(Membership.org_id == org_id, Membership.role == Role.owner)) or 0


def _check_owner_power(auth: Auth, role: str | None, *touched: str | None) -> None:
    """Making or unmaking an owner needs members.manage_owners (held by `role`)."""
    if any(perms.role_matches(t, Role.owner) for t in touched if t) and not allows(role, "members.manage_owners"):
        raise Forbidden("members.manage_owners")


def _member(db: DB, auth: Auth, user_id: uuid.UUID) -> Membership:
    m = db.get(Membership, (auth.org_id, user_id)) if auth.org_id else None
    if m is None:
        raise not_found("Member not found.")
    return m


def remove_from_project(db: DB, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Take a person's role on a project away, and every share they held on it. True if they had one."""
    shares.revoke_all_for(db, project_id, user_id)
    return bool(db.execute(delete(ProjectMember).where(ProjectMember.project_id == project_id,
                                                        ProjectMember.user_id == user_id)).rowcount)


@router.get("/members", response_model=list[MemberOut])
def list_members(auth: MembersView, db: DBDep) -> list[MemberOut]:
    """Everyone in the active workspace, with their workspace role and their project roles."""
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.org_id == auth.org_id).order_by(Membership.joined_at)).all()
    projects: dict[uuid.UUID, list[MemberProject]] = {}
    for pm, title in db.execute(select(ProjectMember, Project.title)
                                .join(Project, Project.id == ProjectMember.project_id)
                                .where(Project.org_id == auth.org_id).order_by(Project.title)).all():
        projects.setdefault(pm.user_id, []).append(MemberProject(project_id=pm.project_id, title=title,
                                                                 role=pm.role))
    return [MemberOut(user_id=u.id, name=u.name, email=u.email, role=m.role, joined_at=m.joined_at,
                      invited_by=m.invited_by, projects=projects.get(u.id, [])) for m, u in rows]


@router.patch("/members/{user_id}", response_model=MemberOut,
              responses={409: {"description": "The last owner can't stop being an owner"}})
def change_role(user_id: uuid.UUID, body: RoleChange, auth: MembersManage, db: DBDep) -> MemberOut:
    """Change a member's workspace role. Only an owner may make or unmake an owner, and the last
    owner keeps their role. Applies on the member's next request."""
    m = _member(db, auth, user_id)
    _check_owner_power(auth, auth.role, m.role, body.role)
    if perms.role_matches(m.role, Role.owner) and not perms.role_matches(body.role, Role.owner) \
            and _owner_count(db, m.org_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, LAST_OWNER)
    m.role = body.role
    db.flush()
    return next(x for x in list_members(auth, db) if x.user_id == user_id)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT,
               responses={409: {"description": "The last owner can't leave"}})
def remove_member(user_id: uuid.UUID, auth: MembersManage, db: DBDep) -> None:
    """Remove someone from the workspace, with their project roles and shares. Their work stays
    (projects keep `created_by`). Applies on their next request."""
    m = _member(db, auth, user_id)
    _check_owner_power(auth, auth.role, m.role)
    if perms.role_matches(m.role, Role.owner) and _owner_count(db, m.org_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, LAST_OWNER)
    for pid in db.scalars(select(ProjectMember.project_id).join(Project, Project.id == ProjectMember.project_id)
                          .where(ProjectMember.user_id == user_id, Project.org_id == m.org_id)).all():
        remove_from_project(db, pid, user_id)
    db.delete(m)
    db.flush()


# --- project members --------------------------------------------------------------------------

def _project_member_out(db: DB, project: Project, pm: ProjectMember) -> ProjectMemberOut:
    user = db.get(User, pm.user_id)
    ws = db.get(Membership, (project.org_id, pm.user_id))
    return ProjectMemberOut(user_id=pm.user_id, name=user.name if user else "", email=user.email if user else "",
                            role=pm.role, workspace_role=ws.role if ws else pm.role, added_by=pm.added_by,
                            added_at=pm.added_at)


def _workspace_role(db: DB, project: Project, user_id: uuid.UUID) -> str | None:
    m = db.get(Membership, (project.org_id, user_id))
    return m.role if m else None


def _project_member(db: DB, project_id: uuid.UUID, user_id: uuid.UUID) -> ProjectMember:
    pm = db.get(ProjectMember, (project_id, user_id))
    if pm is None:
        raise not_found("This person has no role on the project.")
    return pm


@router.get("/projects/{project_id}/members", response_model=list[ProjectMemberOut])
def list_project_members(project_id: uuid.UUID, auth: MembersManage, db: DBDep) -> list[ProjectMemberOut]:
    """People holding a role on this project (which applies there instead of their workspace role)."""
    project = load_project(db, auth, project_id)
    rows = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)
                      .order_by(ProjectMember.added_at)).all()
    return [_project_member_out(db, project, pm) for pm in rows]


@router.post("/projects/{project_id}/members", status_code=status.HTTP_201_CREATED,
             response_model=ProjectMemberOut,
             responses={409: {"description": "Already has a role on the project"},
                        422: {"description": "Not a member of the workspace"}})
@activity.logged
def add_project_member(project_id: uuid.UUID, body: ProjectMemberAdd, auth: MembersManage,
                       db: DBDep) -> ProjectMemberOut:
    """Give a workspace member a role on this project."""
    project = load_project(db, auth, project_id)
    if db.get(Membership, (project.org_id, body.user_id)) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This person is not a member of the workspace.")
    if db.get(ProjectMember, (project.id, body.user_id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This person already has a role on the project.")
    # a project role replaces the workspace role there, so giving one to an owner can unmake them
    _check_owner_power(auth, auth.project_role, body.role, _workspace_role(db, project, body.user_id))
    pm = ProjectMember(company_id=project.company_id, project_id=project.id, user_id=body.user_id,
                       role=body.role, added_by=auth.user.id, added_at=dt.datetime.now(dt.UTC))
    db.add(pm)
    db.flush()
    out = _project_member_out(db, project, pm)
    activity.record(db, auth, project.id, "added", "member", body.user_id,
                    f"{auth.user.name} gave {out.name} the {body.role} role on this project", {"role": body.role})
    return out


@router.patch("/projects/{project_id}/members/{user_id}", response_model=ProjectMemberOut)
@activity.logged
def change_project_role(project_id: uuid.UUID, user_id: uuid.UUID, body: RoleChange, auth: MembersManage,
                        db: DBDep) -> ProjectMemberOut:
    project = load_project(db, auth, project_id)
    pm = _project_member(db, project.id, user_id)
    _check_owner_power(auth, auth.project_role, pm.role, body.role, _workspace_role(db, project, user_id))
    before = str(pm.role)
    pm.role = body.role
    db.flush()
    out = _project_member_out(db, project, pm)
    if before != body.role:
        activity.record(db, auth, project.id, "changed_role", "member", user_id,
                        f"{auth.user.name} changed {out.name}'s role on this project from {before} to {body.role}",
                        {"from": before, "to": body.role})
    return out


@router.delete("/projects/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
@activity.logged
def remove_project_member(project_id: uuid.UUID, user_id: uuid.UUID, auth: MembersManage, db: DBDep) -> None:
    """Take away a person's role on this project, and revoke every share they held on it. A client
    then no longer sees the project at all."""
    project = load_project(db, auth, project_id)
    pm = _project_member(db, project.id, user_id)
    _check_owner_power(auth, auth.project_role, pm.role)
    name = _project_member_out(db, project, pm).name
    role = str(pm.role)
    remove_from_project(db, project.id, user_id)
    activity.record(db, auth, project.id, "removed", "member", user_id,
                    f"{auth.user.name} removed {name} from this project", {"role": role})


# --- the workspace -------------------------------------------------------------------------------

@router.patch("/workspace", response_model=Me)
def rename_workspace(body: WorkspaceRename, auth: WorkspaceManage, db: DBDep) -> Me:
    """Rename the active workspace (owners only)."""
    from studio.auth.routes import me

    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the workspace a name.")
    company = db.get(Company, auth.company_id)
    if company is None:
        raise not_found("Workspace not found.")
    company.name = name
    db.flush()
    return me(db, auth)


# --- what may I do ------------------------------------------------------------------------------

@router.get("/me/permissions", response_model=MyPermissions)
def my_permissions(auth: AuthDep, db: DBDep,
                   project_id: Annotated[uuid.UUID | None, Query()] = None) -> MyPermissions:
    """The permissions the signed-in person holds in the active workspace, or on one project (where
    a project role replaces the workspace role). A project they can't see answers 404."""
    if project_id is None:
        return MyPermissions(workspace_role=auth.role, permissions=perms.permissions_of(auth.role))
    found = project_access(db, auth, project_id)
    if found is None:
        raise not_found("Project not found.")
    project, role = found
    return MyPermissions(workspace_role=auth.role, project_id=project.id, project_role=role,
                         permissions=perms.permissions_of(role))


from studio.people.share_routes import router as share_router  # noqa: E402

router.include_router(share_router)
