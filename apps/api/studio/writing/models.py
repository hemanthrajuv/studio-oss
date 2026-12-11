# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mappings of the writing tables (migration 0004 part 1; the migration is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import BigInteger, Boolean, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

_UUID = UUID(as_uuid=True)
CLOCK = text("clock_timestamp()")
_sql = text  # for classes with a column named `text`


def _id() -> Any:
    return mapped_column(_UUID, primary_key=True, server_default=text("gen_random_uuid()"))


class WritingSettings(Base):
    __tablename__ = "writing_settings"
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    entry: Mapped[str] = mapped_column(Text)
    idea_text: Mapped[str | None] = mapped_column(Text)
    brief: Mapped[str] = mapped_column(Text, server_default=text("''"))
    script_round: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    started_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    started_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class WorkItem(Base):
    __tablename__ = "work_items"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    kind: Mapped[str] = mapped_column(Text)
    key: Mapped[str] = mapped_column(Text, server_default=text("''"))
    title: Mapped[str] = mapped_column(Text)
    upstream_item_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    approved_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class WorkVersion(Base):
    __tablename__ = "work_versions"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    item_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    n: Mapped[int] = mapped_column(Integer)
    round: Mapped[int | None] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    changes: Mapped[str] = mapped_column(Text, server_default=text("''"))
    data: Mapped[Any | None] = mapped_column(JSONB)
    by_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    by_model: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    based_on: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    lineage: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    colour: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class ItemApproval(Base):
    __tablename__ = "item_approvals"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    item_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    approved_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    ended_at: Mapped[dt.datetime | None] = mapped_column()
    ended_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)


class VersionNote(Base):
    __tablename__ = "version_notes"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    version_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    text: Mapped[str] = mapped_column(Text)
    quote: Mapped[str | None] = mapped_column(Text)
    line_from: Mapped[int | None] = mapped_column(Integer)
    line_to: Mapped[int | None] = mapped_column(Integer)
    by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    done_by_version_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    done_at: Mapped[dt.datetime | None] = mapped_column()


class PromptSnapshot(Base):
    __tablename__ = "prompt_snapshots"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    sha256: Mapped[str] = mapped_column(Text)
    system: Mapped[str] = mapped_column(Text)
    task: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class Idea(Base):
    __tablename__ = "ideas"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    text: Mapped[str] = mapped_column(Text)
    by_user_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    by_model: Mapped[bool] = mapped_column(Boolean, server_default=_sql("false"))
    model: Mapped[str | None] = mapped_column(Text)
    model_call_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    status: Mapped[str] = mapped_column(Text, server_default=_sql("'idea'"))
    chosen: Mapped[bool] = mapped_column(Boolean, server_default=_sql("false"))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)


class IdeaVote(Base):
    __tablename__ = "idea_votes"
    idea_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class IdeaEvent(Base):
    __tablename__ = "idea_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    idea_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    action: Mapped[str] = mapped_column(Text)
    old_text: Mapped[str | None] = mapped_column(Text)
    new_text: Mapped[str | None] = mapped_column(Text)


class StoryFact(Base):
    __tablename__ = "story_facts"
    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    where_ref: Mapped[str] = mapped_column(Text, server_default=_sql("''"))
    source: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=_sql("'proposed'"))
    origin_type: Mapped[str] = mapped_column(Text)
    origin_id: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)


class FactEvent(Base):
    __tablename__ = "fact_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    fact_id: Mapped[uuid.UUID] = mapped_column(_UUID)
    by: Mapped[uuid.UUID | None] = mapped_column(_UUID)
    at: Mapped[dt.datetime] = mapped_column(server_default=CLOCK)
    field: Mapped[str] = mapped_column(Text)
    old: Mapped[str | None] = mapped_column(Text)
    new: Mapped[str | None] = mapped_column(Text)
