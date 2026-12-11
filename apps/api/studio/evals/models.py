# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the evals tables (migration 0010_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Integer, Numeric, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

U = UUID(as_uuid=True)
PK = dict(primary_key=True, server_default=sa_text("gen_random_uuid()"))
JSON0 = dict(server_default=sa_text("'{}'::jsonb"))


class EvalMonitor(Base):
    __tablename__ = "eval_monitors"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    project_id: Mapped[uuid.UUID] = mapped_column(U)
    prompt_key: Mapped[str] = mapped_column(Text)
    eval_set_ref: Mapped[str] = mapped_column(Text)
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(U)
    judge_ref: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    cadence: Mapped[str] = mapped_column(Text)
    monthly_budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    run_quote_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(U)
    approved_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(U)
    tolerance: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    status: Mapped[str] = mapped_column(Text)
    last_run_at: Mapped[dt.datetime | None]
    next_run_at: Mapped[dt.datetime | None]
    drift_at: Mapped[dt.datetime | None]
    drift: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class EvalSettings(Base):
    __tablename__ = "eval_settings"
    company_id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    kappa_min: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    false_pass_max: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    min_labels: Mapped[int] = mapped_column(Integer)
    arena_min_votes: Mapped[int] = mapped_column(Integer)
    arena_min_voters: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(U)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class CompanyJudge(Base):
    __tablename__ = "company_judges"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    judge_model: Mapped[str] = mapped_column(Text)
    judge_prompt_version: Mapped[str] = mapped_column(Text)
    rubric_key: Mapped[str] = mapped_column(Text)
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(U)
    rubric_label: Mapped[str] = mapped_column(Text)
    uses: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    last_used_at: Mapped[dt.datetime | None]


class LabelTask(Base):
    __tablename__ = "label_tasks"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    judge_ref: Mapped[str] = mapped_column(Text)
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(U)
    sample: Mapped[dict[str, Any]] = mapped_column(JSONB, **JSON0)
    n: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(U)
    job_id: Mapped[uuid.UUID | None] = mapped_column(U)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class LabelItem(Base):
    __tablename__ = "label_items"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    task_id: Mapped[uuid.UUID] = mapped_column(U)
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    position: Mapped[int] = mapped_column(Integer)
    output_ref: Mapped[dict[str, Any]] = mapped_column(JSONB)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, **JSON0)
    judge_result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class Label(Base):
    __tablename__ = "labels"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    item_id: Mapped[uuid.UUID] = mapped_column(U)
    labeller_id: Mapped[uuid.UUID] = mapped_column(U)
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONB, **JSON0)
    overall: Mapped[bool]
    note: Mapped[str] = mapped_column(Text)
    seconds: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class Calibration(Base):
    __tablename__ = "calibrations"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    judge_ref: Mapped[str] = mapped_column(Text)
    n: Mapped[int] = mapped_column(Integer)
    agreement: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    kappa: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    false_pass: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    intervals: Mapped[dict[str, Any]] = mapped_column(JSONB, **JSON0)
    per_criterion: Mapped[dict[str, Any]] = mapped_column(JSONB, **JSON0)
    human_kappa: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    status: Mapped[str] = mapped_column(Text)
    computed_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


EVALS_TENANT_MODELS = [EvalMonitor, EvalSettings, CompanyJudge, LabelTask, LabelItem, Label, Calibration]
