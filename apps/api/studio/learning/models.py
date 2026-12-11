# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the learning-loop tables (migration 0010_1 is the source of truth).

Shipped prompts, rubrics and eval cases are not here: they live in the library file (`studio.library`).
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ARRAY, Computed, Integer, Numeric, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

UUIDPK = dict(primary_key=True, server_default=sa_text("gen_random_uuid()"))
U = UUID(as_uuid=True)


def _cid() -> Mapped[uuid.UUID]:
    return mapped_column(U)


class Trace(Base):
    __tablename__ = "traces"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    job_id: Mapped[uuid.UUID | None] = mapped_column(U)
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    workflow: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=sa_text("'running'"))
    started_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    ended_at: Mapped[dt.datetime | None]
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    subject_kind: Mapped[str | None] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(U)


class TraceSpan(Base):
    __tablename__ = "trace_spans"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    trace_id: Mapped[uuid.UUID] = mapped_column(U)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(U)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    started_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(Text)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(U)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    input_excerpt: Mapped[str | None] = mapped_column(Text)
    output_excerpt: Mapped[str | None] = mapped_column(Text)
    payload_asset_id: Mapped[uuid.UUID | None] = mapped_column(U)
    refs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    flag: Mapped[bool] = mapped_column(server_default=sa_text("false"))


class CompanyPrompt(Base):
    __tablename__ = "company_prompts"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    prompt_key: Mapped[str] = mapped_column(Text)
    live_version_id: Mapped[uuid.UUID] = mapped_column(U)
    live_origin: Mapped[str] = mapped_column(Text)
    live_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    live_by: Mapped[uuid.UUID | None] = mapped_column(U)


class CompanyPromptVersion(Base):
    __tablename__ = "company_prompt_versions"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    prompt_key: Mapped[str] = mapped_column(Text)
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(U)
    label: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    variables: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=sa_text("'{}'"))
    status: Mapped[str] = mapped_column(Text, server_default=sa_text("'candidate'"))
    why: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    source: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class PromptPromotion(Base):
    __tablename__ = "prompt_promotions"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    prompt_key: Mapped[str] = mapped_column(Text)
    from_version_id: Mapped[uuid.UUID | None] = mapped_column(U)
    to_version_id: Mapped[uuid.UUID] = mapped_column(U)
    kind: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    promoted_by: Mapped[uuid.UUID | None] = mapped_column(U)
    promoted_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class RejectionCluster(Base):
    __tablename__ = "rejection_clusters"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    reason_code: Mapped[str] = mapped_column(Text)
    prompt_key: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(Text, server_default=sa_text("'collecting'"))
    suggestion: Mapped[str | None] = mapped_column(Text)
    proposed_text: Mapped[str | None] = mapped_column(Text)
    suggestion_entry_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=sa_text("'{}'"))
    candidate_version_id: Mapped[uuid.UUID | None] = mapped_column(U)
    live_at: Mapped[dt.datetime | None]
    first_flag_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    last_flag_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class CompanyRubric(Base):
    __tablename__ = "company_rubrics"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    rubric_key: Mapped[str] = mapped_column(Text)
    live_version_id: Mapped[uuid.UUID] = mapped_column(U)
    live_origin: Mapped[str] = mapped_column(Text)
    live_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    live_by: Mapped[uuid.UUID | None] = mapped_column(U)


class CompanyRubricVersion(Base):
    __tablename__ = "company_rubric_versions"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    rubric_key: Mapped[str] = mapped_column(Text)
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(U)
    label: Mapped[str] = mapped_column(Text)
    criteria: Mapped[list[Any]] = mapped_column(JSONB)
    pass_threshold: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    why: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class EvalSet(Base):
    __tablename__ = "eval_sets"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    name: Mapped[str] = mapped_column(Text)
    prompt_key: Mapped[str | None] = mapped_column(Text)
    rubric_key: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class EvalCase(Base):
    __tablename__ = "eval_cases"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    set_id: Mapped[uuid.UUID] = mapped_column(U)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    human_verdict: Mapped[str | None] = mapped_column(Text)
    from_subject_kind: Mapped[str | None] = mapped_column(Text)
    from_subject_id: Mapped[uuid.UUID | None] = mapped_column(U)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    prompt_key: Mapped[str] = mapped_column(Text)
    candidate_version_id: Mapped[uuid.UUID] = mapped_column(U)
    live_version_id: Mapped[uuid.UUID] = mapped_column(U)
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(U)
    eval_set_ref: Mapped[str] = mapped_column(Text)
    case_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=sa_text("'{}'"))
    quote_id: Mapped[uuid.UUID | None] = mapped_column(U)
    status: Mapped[str] = mapped_column(Text, server_default=sa_text("'queued'"))
    candidate_mean: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    live_mean: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    candidate_passed: Mapped[int | None] = mapped_column(Integer)
    live_passed: Mapped[int | None] = mapped_column(Integer)
    cases: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    won: Mapped[bool | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    job_id: Mapped[uuid.UUID | None] = mapped_column(U)
    trace_id: Mapped[uuid.UUID | None] = mapped_column(U)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    finished_at: Mapped[dt.datetime | None]


class EvalResult(Base):
    __tablename__ = "eval_results"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = _cid()
    run_id: Mapped[uuid.UUID] = mapped_column(U)
    case_id: Mapped[str] = mapped_column(Text)
    variant: Mapped[str] = mapped_column(Text)
    output_ref: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    passed: Mapped[bool | None]
    criteria: Mapped[list[Any]] = mapped_column(JSONB, server_default=sa_text("'[]'::jsonb"))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class PackInstalled(Base):
    __tablename__ = "packs_installed"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    version: Mapped[str | None] = mapped_column(Text)
    licence: Mapped[str | None] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    status: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    entries: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    loaded_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class PackEntry(Base):
    __tablename__ = "pack_entries"
    pack: Mapped[str] = mapped_column(Text, primary_key=True)
    entry_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pack_version: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    sources: Mapped[list[Any]] = mapped_column(JSONB, server_default=sa_text("'[]'::jsonb"))
    licence: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    search: Mapped[Any] = mapped_column(TSVECTOR, Computed("to_tsvector('english', search_text)", persisted=True))
    file: Mapped[str | None] = mapped_column(Text)
    file_sha256: Mapped[str | None] = mapped_column(Text)


LEARNING_TENANT_MODELS = [Trace, TraceSpan, CompanyPrompt, CompanyPromptVersion, PromptPromotion, RejectionCluster,
                          CompanyRubric, CompanyRubricVersion, EvalSet, EvalCase, EvalRun, EvalResult]
