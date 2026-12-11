# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the copilot tables (migration 0012_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Integer, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

U = UUID(as_uuid=True)
PK = dict(primary_key=True, server_default=sa_text("gen_random_uuid()"))


class CopilotThread(Base):
    __tablename__ = "copilot_threads"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    user_id: Mapped[uuid.UUID] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class CopilotMessage(Base):
    __tablename__ = "copilot_messages"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    thread_id: Mapped[uuid.UUID] = mapped_column(U)
    role: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    page: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    citations: Mapped[list[Any]] = mapped_column(JSONB, server_default=sa_text("'[]'::jsonb"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class CopilotAction(Base):
    __tablename__ = "copilot_actions"
    id: Mapped[uuid.UUID] = mapped_column(U, **PK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    thread_id: Mapped[uuid.UUID] = mapped_column(U)
    message_id: Mapped[uuid.UUID | None] = mapped_column(U)
    user_id: Mapped[uuid.UUID] = mapped_column(U)
    tool: Mapped[str] = mapped_column(Text)
    args: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    summary: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(U)
    quote: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default=sa_text("'proposed'"))
    result_status: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[Any] = mapped_column(JSONB)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column()
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    expires_at: Mapped[dt.datetime] = mapped_column(server_default=sa_text("now() + interval '10 minutes'"))


COPILOT_TENANT_MODELS = [CopilotThread, CopilotMessage, CopilotAction]
