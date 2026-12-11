# SPDX-License-Identifier: AGPL-3.0-or-later
"""Request and response shapes for templates, stages, gates and the activity log."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from studio.projects.kinds import STAGE_KINDS

StageKind = Literal[STAGE_KINDS]  # type: ignore[valid-type]
RoleName = Literal["owner", "producer", "director", "artist", "editor", "reviewer", "client"]
GateState = Literal["none", "open", "passed", "needs_look"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TemplateStage(BaseModel):
    kind: StageKind
    name: str = Field(min_length=1, max_length=80)
    gate: str | None = Field(default=None, max_length=40,
                             description='Display name of the gate ("Gate A", "Sign-off") or null.')
    approver_role: RoleName | None = None
    approver_user_id: uuid.UUID | None = None


class TemplateOut(BaseModel):
    id: str = Field(description='Built-in key such as "short-film", or the uuid of a house template.')
    name: str
    description: str | None
    builtin: bool
    settings: dict[str, Any] = {}
    stages: list[TemplateStage]


class TemplateCreate(Strict):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class TemplatePatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    stages: list[TemplateStage] | None = Field(default=None, min_length=1)


class GateCheckOut(BaseModel):
    idx: int
    label: str
    checked: bool
    by: uuid.UUID | None = None
    by_name: str | None = None
    at: dt.datetime | None = None


class GatePassOut(BaseModel):
    id: uuid.UUID
    passed_by: uuid.UUID | None
    passed_by_name: str | None
    passed_at: dt.datetime
    anyway: bool
    open_checks: list[str]
    reason: str | None
    approved_versions: dict[str, Any]
    reopened_at: dt.datetime | None
    reopened_by: uuid.UUID | None
    reopened_by_name: str | None
    reopen_reason: str | None


class StageOut(BaseModel):
    id: uuid.UUID
    kind: StageKind
    name: str
    position: int
    gate: str | None
    approver_role: RoleName | None
    approver_user_id: uuid.UUID | None
    approver_name: str | None = Field(description="Who can pass the gate, in words.")
    checklist: list[str]
    checks: list[GateCheckOut]
    state: GateState
    locked: bool = Field(description="An earlier gate has not passed: new work here is refused.")
    waiting_for: str | None = Field(description="The gate this stage waits for, when locked.")
    needs_look: list[str] = Field(description="Approved items whose approved version changed since the pass.")
    unmet: list[str] = Field(description="Unmet gate requirements.")
    passes: list[GatePassOut] = Field(description="Newest first.")
    can_pass: bool = Field(description="The caller may pass or reopen this gate.")
    task_count: int


class StageCreate(Strict):
    kind: StageKind
    name: str = Field(min_length=1, max_length=80)
    gate: str | None = Field(default=None, min_length=1, max_length=40)
    approver_role: RoleName | None = None
    approver_user_id: uuid.UUID | None = None
    after_stage_id: uuid.UUID | None = Field(default=None, description="Insert after this stage; first when null.")


class StagePatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    gate: str | None = Field(default=None, min_length=1, max_length=40)
    approver_role: RoleName | None = None
    approver_user_id: uuid.UUID | None = None


class StageReorder(Strict):
    stage_ids: list[uuid.UUID] = Field(min_length=1)


class CheckSet(Strict):
    checked: bool


class GatePassIn(Strict):
    anyway: bool = False
    reason: str | None = Field(default=None, max_length=1000)


class GateReopenIn(Strict):
    reason: str = Field(min_length=1, max_length=1000)


class ActivityOut(BaseModel):
    id: int
    at: dt.datetime
    actor_id: uuid.UUID | None
    actor_name: str | None
    via: Literal["app", "copilot", "token", "system"]
    verb: str
    item_type: str
    item_id: str | None
    summary: str
    item_url: str | None
    item_title: str | None
    item_removed: bool


class ActivityPage(BaseModel):
    items: list[ActivityOut]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next (older) page.")
