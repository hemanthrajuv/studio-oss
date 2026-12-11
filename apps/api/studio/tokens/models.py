# SPDX-License-Identifier: AGPL-3.0-or-later
"""ORM mapping of api_tokens (migration 0012_1 is the source of truth)."""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ARRAY, LargeBinary, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from studio.db.models import NOW, Base

U = UUID(as_uuid=True)


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, server_default=sa_text("gen_random_uuid()"))
    company_id: Mapped[uuid.UUID] = mapped_column(U)
    user_id: Mapped[uuid.UUID] = mapped_column(U)
    name: Mapped[str] = mapped_column(Text)
    prefix: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    project_id: Mapped[uuid.UUID | None] = mapped_column(U)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    last_used_at: Mapped[dt.datetime | None] = mapped_column()
    expires_at: Mapped[dt.datetime | None] = mapped_column()
    revoked_at: Mapped[dt.datetime | None] = mapped_column()
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(U)
