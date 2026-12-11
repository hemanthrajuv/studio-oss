# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the pre-production tables (migration 0005_1 is the source of truth).

The library tables (`library_assets`, `project_assets`, `character_locks`, `lock_tests`) are mapped
here too, so breakdown, cards and the library share one mapping.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ARRAY, Boolean, Float, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import Base

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class LibraryAsset(Base):
    __tablename__ = "library_assets"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)  # None = company-wide
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    base_asset_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    card_item_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    archived_at: Mapped[dt.datetime | None]


class ProjectAsset(Base):
    __tablename__ = "project_assets"
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    added_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    added_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class BreakdownElement(Base):
    __tablename__ = "breakdown_elements"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    kind: Mapped[str] = mapped_column(Text)            # scene | beat | character | location | prop
    key: Mapped[str] = mapped_column(Text)             # scene id, beat id or normalised name
    parent_key: Mapped[str | None] = mapped_column(Text)  # beat -> scene id, scene -> act id
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    model_data: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    overrides: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    origin: Mapped[str] = mapped_column(Text, server_default=text("'model'"))
    removed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    script_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    first_version: Mapped[int | None] = mapped_column(Integer)
    last_version: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)

    @property
    def data(self) -> dict:
        """Effective data: what the model said, with a person's overrides on top."""
        return {**(self.model_data or {}), **(self.overrides or {})}


class CharacterLock(Base):
    __tablename__ = "character_locks"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    asset_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    n: Mapped[int] = mapped_column(Integer)
    descriptor: Mapped[str] = mapped_column(Text)
    plate_media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    based_on_card_version: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    state: Mapped[str] = mapped_column(Text, server_default=text("'testing'"))
    held_at: Mapped[dt.datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class LockTest(Base):
    __tablename__ = "lock_tests"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    lock_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    idx: Mapped[int] = mapped_column(Integer)
    purpose: Mapped[str] = mapped_column(Text)
    hint: Mapped[str] = mapped_column(Text, server_default=text("''"))
    media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    origin: Mapped[str] = mapped_column(Text, server_default=text("'uploaded'"))
    verdict: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    note: Mapped[str | None] = mapped_column(Text)
    judged_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    judged_at: Mapped[dt.datetime | None]


class Shot(Base):
    __tablename__ = "shots"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    scene_element_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    beat_key: Mapped[str | None] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    size: Mapped[str | None] = mapped_column(Text)
    angle: Mapped[str | None] = mapped_column(Text)
    lens_mm: Mapped[Decimal | None] = mapped_column(Numeric)
    move: Mapped[str | None] = mapped_column(Text)
    light: Mapped[str | None] = mapped_column(Text)
    seconds: Mapped[Decimal] = mapped_column(Numeric, server_default=text("3"))
    action: Mapped[str] = mapped_column(Text, server_default=text("''"))
    keyframe_prompt: Mapped[str] = mapped_column(Text, server_default=text("''"))
    motion_prompt: Mapped[str] = mapped_column(Text, server_default=text("''"))
    keyframe_origin: Mapped[str] = mapped_column(Text, server_default=text("'new'"))
    transition_in: Mapped[str | None] = mapped_column(Text)
    transition_out: Mapped[str | None] = mapped_column(Text)
    screen_direction: Mapped[str] = mapped_column(Text, server_default=text("'neutral'"))
    has_text: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    pair_type: Mapped[str] = mapped_column(Text, server_default=text("'take_whole'"))
    keep_length: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    complexity: Mapped[Decimal | None] = mapped_column(Numeric)
    complexity_band: Mapped[str | None] = mapped_column(Text)
    complexity_factors: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    source_card_version: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    needs_look: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    board_frame_media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    chosen_keyframe_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    chosen_take_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    archived_at: Mapped[dt.datetime | None]


class ShotRevision(Base):
    __tablename__ = "shot_revisions"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    shot_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    reason: Mapped[str] = mapped_column(Text)
    before: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    after: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    snap_batch_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)


class MusicTrack(Base):
    __tablename__ = "music_tracks"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    media_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    title: Mapped[str] = mapped_column(Text, server_default=text("''"))
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    tempo_bpm: Mapped[Decimal | None] = mapped_column(Numeric)
    time_signature: Mapped[str | None] = mapped_column(Text)
    beats: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    downbeats: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    bar_count: Mapped[int | None] = mapped_column(Integer)
    duration_s: Mapped[Decimal | None] = mapped_column(Numeric)
    vocal_regions: Mapped[list | None] = mapped_column(JSONB)
    vocal_method: Mapped[str | None] = mapped_column(Text)
    analysed_with: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


TENANT_MODELS = [LibraryAsset, ProjectAsset, BreakdownElement, CharacterLock, LockTest, Shot, ShotRevision,
                 MusicTrack]
