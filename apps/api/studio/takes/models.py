# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the takes-and-edits tables (migration 0007_1 is the source of truth).

Columns this change adds to other changes' tables (`shots.insert_for_take_id`, `insert_range`, `saved_by`,
`reroll_count`; `keyframes.source_take_id`, `batch_edit_id`; `character_locks.one_sided_features`) are
read and written with SQL here until their owners map them.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ARRAY, BigInteger, Boolean, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import Base

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")
_J0 = text("'{}'::jsonb")
_JL = text("'[]'::jsonb")
_EMPTY = text("''")


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class TakePair(Base):
    __tablename__ = "take_pairs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    shot_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    keyframe_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    pair_type: Mapped[str] = mapped_column(Text)
    tier: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    quote_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    state: Mapped[str] = mapped_column(Text, server_default=text("'quoted'"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Take(Base):
    __tablename__ = "takes"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    shot_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    pair_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    slot: Mapped[str | None] = mapped_column(Text)
    n: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    tier: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    relation: Mapped[str] = mapped_column(Text, server_default=text("'pair'"))
    parent_take_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    keyframe_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    duration_s: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    fps: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    motion_prompt_typed: Mapped[str] = mapped_column(Text, server_default=text("''"))
    motion_prompt_sent: Mapped[str] = mapped_column(Text, server_default=text("''"))
    prompt_parts: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    chips: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    references: Mapped[list[Any]] = mapped_column("references", JSONB, server_default=_JL)
    model_id: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str] = mapped_column(Text)
    seed: Mapped[int | None] = mapped_column(BigInteger)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    run_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    licence_ack: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    ops: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    needs_look: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    needs_look_reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class TakeSelect(Base):
    __tablename__ = "take_selects"
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    pair_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    take_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    in_s: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    out_s: Mapped[Decimal] = mapped_column(Numeric(10, 4))


class BatchEdit(Base):
    __tablename__ = "batch_edits"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    instruction: Mapped[str] = mapped_column(Text)
    model_id: Mapped[str] = mapped_column(Text)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    item_count: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Voice(Base):
    __tablename__ = "voices"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    character_asset_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    n: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    model_id: Mapped[str | None] = mapped_column(Text)
    reference_media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    candidates: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    state: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class VoiceLine(Base):
    __tablename__ = "voice_lines"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    character_asset_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    beat_element_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    scene_key: Mapped[str | None] = mapped_column(Text)
    beat_key: Mapped[str | None] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(Text, server_default=text("''"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    # last: the attribute name shadows sqlalchemy's text() for the rest of the class body
    text: Mapped[str] = mapped_column(Text, server_default=_EMPTY)


class AudioClip(Base):
    __tablename__ = "audio_clips"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    kind: Mapped[str] = mapped_column(Text)
    voice_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    line_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    cue_key: Mapped[str | None] = mapped_column(Text)
    media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    duration_s: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    placement: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    prompt_sent: Mapped[str] = mapped_column(Text, server_default=text("''"))
    model_id: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str] = mapped_column(Text)
    seed: Mapped[int | None] = mapped_column(BigInteger)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    run_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    parent_clip_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    chosen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class BlockingRun(Base):
    __tablename__ = "blocking_runs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    shot_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    n: Mapped[int] = mapped_column(Integer)
    script: Mapped[str] = mapped_column(Text, server_default=text("''"))
    notes: Mapped[str] = mapped_column(Text, server_default=text("''"))
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    origin: Mapped[str] = mapped_column(Text, server_default=text("'model'"))
    state: Mapped[str] = mapped_column(Text, server_default=text("'drafting'"))
    error: Mapped[str | None] = mapped_column(Text)
    problems: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    output_media_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(_UUID), server_default=text("'{}'"))
    reference_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    render_kind: Mapped[str] = mapped_column(Text, server_default=text("'still'"))
    limits: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    model_call_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    finished_at: Mapped[dt.datetime | None]


class VendorPrice(Base):
    __tablename__ = "vendor_prices"
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    unit: Mapped[str] = mapped_column(Text)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    currency: Mapped[str] = mapped_column(Text, server_default=text("'USD'"))
    fetched_at: Mapped[dt.datetime] = mapped_column(server_default=text("now()"))


TAKES_TENANT_MODELS = [TakePair, Take, TakeSelect, BatchEdit, Voice, VoiceLine, AudioClip, BlockingRun,
                       VendorPrice]
