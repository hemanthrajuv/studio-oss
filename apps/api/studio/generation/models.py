# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the generation tables (migrations 0006_1 and 0006_2 are the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ARRAY, BigInteger, Integer, LargeBinary, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

UUIDPK = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class ProviderAccount(Base):
    __tablename__ = "provider_accounts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[str] = mapped_column(Text)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    secret_ct: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_last4: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    last_test: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ModelCatalog(Base):
    __tablename__ = "model_catalog"
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    operations: Mapped[list[str]] = mapped_column(ARRAY(Text))
    max_refs: Mapped[int] = mapped_column(Integer)
    supports_seed: Mapped[bool]
    supports_cancel: Mapped[bool]
    price_basis: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text)
    requires_account: Mapped[bool]
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ModelSetting(Base):
    __tablename__ = "model_settings"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    step: Mapped[str] = mapped_column(Text)
    band: Mapped[str | None] = mapped_column(Text)
    model_id: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ModelLicence(Base):
    __tablename__ = "model_licences"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    commercial_use: Mapped[bool | None]
    research_only: Mapped[bool | None]
    barred_territories: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    credit_line: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[dt.date | None]
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ProjectUsage(Base):
    __tablename__ = "project_usage"
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    intended_use: Mapped[str] = mapped_column(Text, server_default=text("'private'"))
    territories: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ComfyWorkflow(Base):
    __tablename__ = "comfy_workflows"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text, server_default=text("''"))
    kind: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    graph: Mapped[dict[str, Any]] = mapped_column(JSONB)
    bindings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    defaults: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    default_gpu_seconds: Mapped[Decimal] = mapped_column(Numeric(12, 3), server_default=text("30"))
    max_refs: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class Quote(Base):
    __tablename__ = "quotes"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    purpose: Mapped[str] = mapped_column(Text)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    items: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    total_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), server_default=text("0"))
    gpu_seconds: Mapped[Decimal] = mapped_column(Numeric(14, 3), server_default=text("0"))
    warnings: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    expires_at: Mapped[dt.datetime] = mapped_column(server_default=text("now() + interval '15 minutes'"))
    state: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    accepted_at: Mapped[dt.datetime | None]
    accepted_via: Mapped[str | None] = mapped_column(Text)
    accepted_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    acknowledged: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    replaced_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    retry_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class GenerationRun(Base):
    __tablename__ = "generation_runs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[str] = mapped_column(Text)
    model_id: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_handle: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(Text, server_default=text("'running'"))
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("0"))
    gpu_seconds: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    wall_s: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    peak_vram_mb: Mapped[Decimal | None] = mapped_column(Numeric(12, 1))
    charged: Mapped[bool] = mapped_column(server_default=text("false"))
    output_media_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default=text("'{}'"))
    retry_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    target: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    started_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    finished_at: Mapped[dt.datetime | None]


class PresetEntry(Base):
    __tablename__ = "preset_entries"
    pack_id: Mapped[str] = mapped_column(Text, primary_key=True)
    entry_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pack_version: Mapped[str] = mapped_column(Text)
    group: Mapped[str] = mapped_column("group", Text)
    label: Mapped[str] = mapped_column(Text)
    phrase: Mapped[str] = mapped_column(Text)
    why: Mapped[str] = mapped_column(Text, server_default=text("''"))
    sources: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    match: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class Keyframe(Base):
    __tablename__ = "keyframes"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lock_test_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    n: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    tier: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    relation: Mapped[str] = mapped_column(Text, server_default=text("'new'"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    media_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    prompt_typed: Mapped[str] = mapped_column(Text, server_default=text("''"))
    prompt_sent: Mapped[str] = mapped_column(Text, server_default=text("''"))
    prompt_parts: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    chips: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    references: Mapped[list[Any]] = mapped_column("references", JSONB, server_default=text("'[]'::jsonb"))
    lock_versions: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    model_id: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str] = mapped_column(Text)
    seed: Mapped[int | None] = mapped_column(BigInteger)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    licence_ack: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    needs_look: Mapped[bool] = mapped_column(server_default=text("false"))
    needs_look_reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ShotReference(Base):
    __tablename__ = "shot_references"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    source_kind: Mapped[str] = mapped_column(Text)
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lock_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    keyframe_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    media_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    subject_asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    role: Mapped[str] = mapped_column(Text, server_default=text("'style'"))
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    phash: Mapped[int | None] = mapped_column(BigInteger)
    origin: Mapped[str] = mapped_column(Text, server_default=text("'you'"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


GEN_TENANT_MODELS = [ProviderAccount, ModelSetting, ModelLicence, ProjectUsage, ComfyWorkflow, Quote,
                     GenerationRun, Keyframe, ShotReference]
