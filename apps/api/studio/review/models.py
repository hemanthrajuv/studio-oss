# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of review-and-approval's tables (migration 0008_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Integer, LargeBinary, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base, RoleType

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class Verdict(Base):
    __tablename__ = "review_verdicts"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    verdict: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    by_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    via: Mapped[str] = mapped_column(Text, server_default=text("'app'"))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Flag(Base):
    __tablename__ = "review_flags"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    verdict_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    shot_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    reason_code: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    by_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    lineage: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    model: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Mark(Base):
    __tablename__ = "review_marks"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    mark: Mapped[str] = mapped_column(Text, server_default=text("'needs_look'"))
    because_kind: Mapped[str] = mapped_column(Text)
    because_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    because_verdict_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    cleared_at: Mapped[dt.datetime | None]


class GateRule(Base):
    __tablename__ = "review_gate_rules"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    gate: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    approver_role: Mapped[str | None] = mapped_column(RoleType)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class Comment(Base):
    __tablename__ = "review_comments"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    frame: Mapped[int | None] = mapped_column(Integer)
    x: Mapped[float | None]
    y: Mapped[float | None]
    body: Mapped[str] = mapped_column(Text)
    drawing: Mapped[Any | None] = mapped_column(JSONB)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    author_link_session_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    author_name: Mapped[str | None] = mapped_column(Text)
    client_round_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    resolved_at: Mapped[dt.datetime | None]
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    task_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    edited_at: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Deliverable(Base):
    __tablename__ = "client_deliverables"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    title: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    current_round_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Round(Base):
    __tablename__ = "client_rounds"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    deliverable_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    number: Mapped[int] = mapped_column(Integer)
    items: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    sent_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    sent_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    closed_at: Mapped[dt.datetime | None]
    decision: Mapped[str | None] = mapped_column(Text)
    decided_by_name: Mapped[str | None] = mapped_column(Text)
    decided_by_session_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    decided_at: Mapped[dt.datetime | None]


class Link(Base):
    __tablename__ = "client_links"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    deliverable_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class LinkSession(Base):
    __tablename__ = "client_link_sessions"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    link_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    display_name: Mapped[str] = mapped_column(Text)
    session_hash: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    last_seen_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class AutoCheck(Base):
    __tablename__ = "auto_checks"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    rubric_key: Mapped[str] = mapped_column(Text)
    rubric_version: Mapped[int] = mapped_column(Integer)
    judge_model: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None]
    passed: Mapped[bool | None]
    criteria: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    usable_spans: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    notes: Mapped[str | None] = mapped_column(Text)
    grid_asset_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    error: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    trace_id: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class ReviewSettings(Base):
    __tablename__ = "project_review_settings"
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    autocheck_enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    grid_frames: Mapped[int] = mapped_column(Integer, server_default=text("9"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


REVIEW_TENANT_MODELS = [Verdict, Flag, Mark, GateRule, Comment, Deliverable, Round, Link, LinkSession, AutoCheck,
                        ReviewSettings]
