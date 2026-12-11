# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the workflow tables (migration 0013_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import Base

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class WorkflowTemplate(Base):
    __tablename__ = "workflow_templates"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    builtin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    source_template_id: Mapped[str | None] = mapped_column(Text)
    source_version: Mapped[int | None] = mapped_column(Integer)
    archived_at: Mapped[dt.datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class WorkflowTemplateVersion(Base):
    __tablename__ = "workflow_template_versions"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    template_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    template_ref: Mapped[str] = mapped_column(Text)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    template_version: Mapped[int] = mapped_column(Integer)
    template_name: Mapped[str] = mapped_column(Text, server_default=text("''"))
    definition: Mapped[dict] = mapped_column(JSONB)
    mode: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=text("'running'"))
    pause_reason: Mapped[str | None] = mapped_column(Text)
    pause_detail: Mapped[str | None] = mapped_column(Text)
    max_rounds: Mapped[int] = mapped_column(Integer, server_default=text("3"))
    budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), server_default=text("0"))
    spent_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), server_default=text("0"))
    quote: Mapped[dict | None] = mapped_column(JSONB)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    accepted_at: Mapped[dt.datetime | None]
    started_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    ended_at: Mapped[dt.datetime | None]


class WorkflowStepRun(Base):
    __tablename__ = "workflow_step_runs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    run_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    step_key: Mapped[str] = mapped_column(Text)
    round: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    step_job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    judge_job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    inputs: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    output_ref: Mapped[dict | None] = mapped_column(JSONB)
    judge_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    judge_reasons: Mapped[Any] = mapped_column(JSONB)
    judge_model_call_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    judge_advisory: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    needs_look: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    model: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("0"))
    trace_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    ended_at: Mapped[dt.datetime | None]


WORKFLOW_TENANT_MODELS = (WorkflowTemplate, WorkflowTemplateVersion, WorkflowRun, WorkflowStepRun)
