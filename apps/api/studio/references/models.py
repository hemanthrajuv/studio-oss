# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the reference tables (migration 0005_1 is the source of truth).

The pictures table is `reference_images` ("references" is an SQL keyword)."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import ARRAY, BigInteger, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import Base

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class ResearchRun(Base):
    __tablename__ = "research_runs"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    asset_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    steer: Mapped[str] = mapped_column(Text, server_default=text("''"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    state: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    proposed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    refused: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    finished_at: Mapped[dt.datetime | None]


class Reference(Base):
    __tablename__ = "reference_images"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    media_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    status: Mapped[str] = mapped_column(Text, server_default=text("'proposed'"))
    origin: Mapped[str] = mapped_column(Text)
    source_page_url: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, server_default=text("''"))
    take: Mapped[str] = mapped_column(Text, server_default=text("''"))
    note: Mapped[str] = mapped_column(Text, server_default=text("''"))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    research_run_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    phash: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class ReferenceLink(Base):
    __tablename__ = "reference_links"
    reference_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    target_kind: Mapped[str] = mapped_column(Text, primary_key=True)  # asset | shot
    target_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


TENANT_MODELS = [ResearchRun, Reference, ReferenceLink]
