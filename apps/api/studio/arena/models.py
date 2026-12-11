# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the arena tables (migration 0010_1 is the source of truth)."""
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


class ArenaPool(Base):
    __tablename__ = "arena_pools"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    subject_kind: Mapped[str] = mapped_column(Text)
    subject_ref: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str] = mapped_column(Text)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    closed_at: Mapped[dt.datetime | None]


class ArenaContender(Base):
    __tablename__ = "arena_contenders"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    pool_id: Mapped[uuid.UUID] = mapped_column(U)
    ref_kind: Mapped[str] = mapped_column(Text)
    ref_id: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)


class ArenaBattle(Base):
    __tablename__ = "arena_battles"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    pool_id: Mapped[uuid.UUID] = mapped_column(U)
    input_ref: Mapped[dict[str, Any]] = mapped_column(JSONB)
    a_contender_id: Mapped[uuid.UUID] = mapped_column(U)
    b_contender_id: Mapped[uuid.UUID] = mapped_column(U)
    a_output: Mapped[dict[str, Any]] = mapped_column(JSONB)
    b_output: Mapped[dict[str, Any]] = mapped_column(JSONB)
    a_media_id: Mapped[uuid.UUID | None] = mapped_column(U)
    b_media_id: Mapped[uuid.UUID | None] = mapped_column(U)
    source_ref: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ArenaVote(Base):
    __tablename__ = "arena_votes"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    battle_id: Mapped[uuid.UUID] = mapped_column(U)
    voter_id: Mapped[uuid.UUID] = mapped_column(U)
    shown_left: Mapped[str] = mapped_column(Text)
    choice: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text)
    seconds: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class ArenaRating(Base):
    __tablename__ = "arena_ratings"
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    pool_id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    contender_id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    rating: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    ci_low: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    ci_high: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    wins: Mapped[int] = mapped_column(Integer)
    losses: Mapped[int] = mapped_column(Integer)
    both_bad: Mapped[int] = mapped_column(Integer)
    votes: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


ARENA_TENANT_MODELS = [ArenaPool, ArenaContender, ArenaBattle, ArenaVote, ArenaRating]
