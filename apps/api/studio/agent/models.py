# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the agent-security tables (migration 0011_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ARRAY, Integer, Numeric, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

UUIDPK = dict(primary_key=True, server_default=sa_text("gen_random_uuid()"))
U = UUID(as_uuid=True)


class AgentCall(Base):
    """One agent action: a model call, a tool call, a proposal and its outcome, or a refusal. Append-only."""
    __tablename__ = "agent_calls"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    agent: Mapped[str] = mapped_column(Text)
    via: Mapped[str] = mapped_column(Text)
    user_id: Mapped[uuid.UUID | None] = mapped_column(U)
    token_id: Mapped[uuid.UUID | None] = mapped_column(U)
    job_id: Mapped[uuid.UUID | None] = mapped_column(U)
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(U)
    tool: Mapped[str | None] = mapped_column(Text)
    args: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sa_text("'{}'::jsonb"))
    decision: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    trace_id: Mapped[uuid.UUID | None] = mapped_column(U)
    at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class AgentLimit(Base):
    __tablename__ = "agent_limits"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    scope: Mapped[str] = mapped_column(Text)
    ref: Mapped[str] = mapped_column(Text)
    calls_per_minute: Mapped[int | None] = mapped_column(Integer)
    spend_usd_per_day: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(U)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class AgentSwitch(Base):
    __tablename__ = "agent_switches"
    id: Mapped[uuid.UUID] = mapped_column(U, **UUIDPK)
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    agent: Mapped[str] = mapped_column(Text)
    paused: Mapped[bool] = mapped_column(server_default=sa_text("false"))
    note: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    by: Mapped[uuid.UUID | None] = mapped_column("by", U)
    at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class AgentSettings(Base):
    __tablename__ = "agent_settings"
    company_id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    research_domains: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=sa_text("'{}'"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(U)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


AGENT_TENANT_MODELS = [AgentCall, AgentLimit, AgentSwitch, AgentSettings]
