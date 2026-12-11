# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of `critiques` and `critique_notes` (migration 0004 part 3 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import Base

_UUID = UUID(as_uuid=True)


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class Critique(Base):
    __tablename__ = "critiques"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    round: Mapped[int] = mapped_column(Integer)
    body_md: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    rubric_id: Mapped[str] = mapped_column(Text)
    rubric_version: Mapped[int] = mapped_column(Integer)
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    passed: Mapped[bool]
    lineage: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=text("clock_timestamp()"))


class CritiqueNote(Base):
    __tablename__ = "critique_notes"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    critique_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text, server_default=text("''"))
    line_from: Mapped[int | None] = mapped_column(Integer)
    line_to: Mapped[int | None] = mapped_column(Integer)
    located: Mapped[bool]
    issue: Mapped[str] = mapped_column(Text, server_default=text("''"))
    fix: Mapped[str] = mapped_column(Text, server_default=text("''"))
    criterion_id: Mapped[str | None] = mapped_column(Text)
