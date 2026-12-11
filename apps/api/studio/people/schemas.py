# SPDX-License-Identifier: AGPL-3.0-or-later
"""Request and response shapes for members, project members and permissions."""
from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, Field

from studio.schemas import Role


class MemberProject(BaseModel):
    project_id: uuid.UUID
    title: str
    role: Role = Field(description="The role on this project, which applies there instead of the workspace role.")


class MemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role: Role
    joined_at: dt.datetime
    invited_by: uuid.UUID | None = None
    projects: list[MemberProject] = Field(default_factory=list)


class RoleChange(BaseModel):
    role: Role


class ProjectMemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role: Role
    workspace_role: Role
    added_by: uuid.UUID | None = None
    added_at: dt.datetime


class ProjectMemberAdd(BaseModel):
    user_id: uuid.UUID
    role: Role


class MyPermissions(BaseModel):
    workspace_role: Role | None
    project_id: uuid.UUID | None = None
    project_role: Role | None = Field(default=None, description="The effective role on the project, if asked.")
    permissions: list[str] = Field(description="Every permission the effective role holds, sorted.")


class ShareItem(BaseModel):
    item_type: str = Field(description="A registered item type, e.g. asset.")
    item_id: uuid.UUID


class ShareCreate(BaseModel):
    user_id: uuid.UUID = Field(description="A person holding a role on the project (normally a client).")
    items: list[ShareItem] = Field(min_length=1, max_length=200)


class ShareOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    user_id: uuid.UUID
    user_name: str
    item_type: str
    item_id: uuid.UUID
    shared_by: uuid.UUID | None
    shared_by_name: str | None = None
    shared_at: dt.datetime
    revoked_at: dt.datetime | None = None
    revoked_by: uuid.UUID | None = None


class WorkspaceRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)
