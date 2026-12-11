# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the stage, template, gate and activity tables (migration 0003 parts 1-3).

The migrations are the source of truth; these mappings follow them.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import BigInteger, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base, RoleType

_UUID = UUID(as_uuid=True)


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class ProjectTemplate(Base):
    """A house template (built-ins live in YAML files, see catalog.py)."""
    __tablename__ = "project_templates"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    stages: Mapped[list[dict]] = mapped_column(JSONB)
    settings: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ProjectStage(Base):
    __tablename__ = "project_stages"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    gate: Mapped[str | None] = mapped_column(Text)
    approver_role: Mapped[str | None] = mapped_column(RoleType)
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    checklist: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    removed_at: Mapped[dt.datetime | None]


class GateCheck(Base):
    __tablename__ = "gate_checks"
    stage_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    checked: Mapped[bool]
    by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class GatePass(Base):
    __tablename__ = "gate_passes"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    stage_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    passed_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    passed_at: Mapped[dt.datetime] = mapped_column(server_default=text("clock_timestamp()"))
    anyway: Mapped[bool] = mapped_column(server_default=text("false"))
    open_checks: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    reason: Mapped[str | None] = mapped_column(Text)
    approved_versions: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    reopened_at: Mapped[dt.datetime | None]
    reopened_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    reopen_reason: Mapped[str | None] = mapped_column(Text)


class Activity(Base):
    """Append-only: the app role may only INSERT and SELECT."""
    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=text("clock_timestamp()"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    via: Mapped[str] = mapped_column(Text)
    verb: Mapped[str] = mapped_column(Text)
    item_type: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
