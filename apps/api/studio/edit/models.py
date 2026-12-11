# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the edit-and-delivery tables (migration 0014_1 is the source of truth)."""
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
_J0 = text("'{}'::jsonb")
_JL = text("'[]'::jsonb")


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class Timeline(Base):
    __tablename__ = "timelines"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    name: Mapped[str] = mapped_column(Text, server_default=text("'Main cut'"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class TimelineVersion(Base):
    __tablename__ = "timeline_versions"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version: Mapped[int] = mapped_column(Integer)
    doc: Mapped[dict[str, Any]] = mapped_column(JSONB)
    based_on: Mapped[int | None] = mapped_column(Integer)
    via: Mapped[str] = mapped_column(Text, server_default=text("'editor'"))
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class MediaProxy(Base):
    __tablename__ = "media_proxies"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    asset_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    kind: Mapped[str] = mapped_column(Text)
    asset_ref: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    fps: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    duration_frames: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Render(Base):
    __tablename__ = "renders"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_version_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version: Mapped[int] = mapped_column(Integer)
    purpose: Mapped[str] = mapped_column(Text)
    preset_key: Mapped[str | None] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    duration_frames: Mapped[int | None] = mapped_column(Integer)
    lufs_i: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    true_peak_db: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    silent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    clips: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    ffmpeg_cmd: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    finished_at: Mapped[dt.datetime | None]


class DeliveryPreset(Base):
    __tablename__ = "delivery_presets"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    builtin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class Delivery(Base):
    __tablename__ = "deliveries"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_version_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(Text, server_default=text("'rendering'"))
    captions: Mapped[list[Any] | None] = mapped_column(JSONB)
    done_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    done_at: Mapped[dt.datetime | None]
    override_reason: Mapped[str | None] = mapped_column(Text)
    open_items: Mapped[list[Any]] = mapped_column(JSONB, server_default=_JL)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class DeliveryOutput(Base):
    __tablename__ = "delivery_outputs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    delivery_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    preset_key: Mapped[str] = mapped_column(Text)
    preset: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reframe: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    render_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    client_review_deliverable_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class DeliveryCheckItem(Base):
    __tablename__ = "delivery_check_items"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    delivery_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    ticked_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    ticked_at: Mapped[dt.datetime | None]


class ClipUpscale(Base):
    __tablename__ = "clip_upscales"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    timeline_clip_id: Mapped[str] = mapped_column(Text)
    take_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    take_version: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    factor: Mapped[int] = mapped_column(Integer)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    quote: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=_J0)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    state: Mapped[str] = mapped_column(Text, server_default=text("'quoted'"))
    error: Mapped[str | None] = mapped_column(Text)
    result_take_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


EDIT_TENANT_MODELS = [Timeline, TimelineVersion, MediaProxy, Render, DeliveryPreset, Delivery, DeliveryOutput,
                      DeliveryCheckItem, ClipUpscale]
