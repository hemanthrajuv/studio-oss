# SPDX-License-Identifier: AGPL-3.0-or-later
"""Request and response shapes. These are the OpenAPI schema the web client is generated from."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


Role = Literal["owner", "producer", "director", "artist", "editor", "reviewer", "client"]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOut(Out):
    id: uuid.UUID
    email: str
    name: str


class OrgOut(Out):
    id: uuid.UUID
    name: str
    company_id: uuid.UUID
    company_name: str
    role: Role
    active: bool


class WorkspaceOut(BaseModel):
    """The active workspace. `team` is true with more than one member or a pending invitation; team-only
    screens (Team, roles, spend by person) are shown only then."""
    org_id: uuid.UUID
    company_id: uuid.UUID
    name: str
    role: Role
    team: bool


class Me(BaseModel):
    user: UserOut
    orgs: list[OrgOut]
    active_org_id: uuid.UUID | None
    workspace: WorkspaceOut | None = None
    csrf_token: str = Field(description="Send as X-CSRF-Token on every POST, PUT, PATCH and DELETE.")


class SignUp(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(max_length=200)
    password: str = Field(description="At least 10 characters.", max_length=1024)


class SignIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class ProjectOut(Out):
    id: uuid.UUID
    org_id: uuid.UUID
    title: str
    kind: str
    created_at: dt.datetime
    updated_at: dt.datetime
    template_key: str | None = None
    due_on: dt.date | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class ProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="film", min_length=1, max_length=40)
    template: str | None = Field(default=None, max_length=80,
                                 description='Template id from GET /project-templates; short film when omitted.')
    due_on: dt.date | None = None


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    due_on: dt.date | None = None
    kind: str | None = Field(default=None, min_length=1, max_length=40)


class AssetOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    filename: str
    content_type: str
    size: int
    sha256: str
    created_at: dt.datetime


class MediaUrl(BaseModel):
    url: str = Field(description="Same-origin path, valid until expires_at.")
    expires_at: dt.datetime


class JobOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    pool: str
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    attempts: int
    max_attempts: int
    result: Any | None = None
    error: str | None = None
    created_at: dt.datetime
    started_at: dt.datetime | None = None
    finished_at: dt.datetime | None = None


class JobCreate(BaseModel):
    kind: str = Field(description="A job kind that may be started from the API, e.g. demo.echo.")
    input: dict[str, Any] = Field(default_factory=dict)


class JobEventOut(BaseModel):
    """One server-sent event: `id`, `event` (the kind) and `data` (the payload as JSON).

    progress: {"message": str}   text: {"chunk": str}
    state:    {"state": str, "error"?: str, "result"?: any}
    voiced:   {"index": int, "url": str, "cached": bool}   (readaloud.voice: one paragraph is ready)
    """

    id: int
    kind: Literal["progress", "state", "text", "voiced"]
    at: dt.datetime
    payload: dict[str, Any]


class Health(BaseModel):
    status: Literal["ok", "unhealthy"]
    checks: dict[str, str]
    packs: dict[str, str] = {}  # pack name -> "ok" or "invalid: <error>" (an invalid pack is skipped, not fatal)
