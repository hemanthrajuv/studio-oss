# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guest access: items of a project shared with a client, and the visibility check features call.

Features call `visible(db, auth, project_id, item_type, ids)` in their list and get handlers. For any
effective role but client it returns every id; for a client, only ids with an unrevoked share.
"""
from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, Session as DB, mapped_column

from studio.db.models import NOW, Base
from studio.people import item_types  # noqa: F401  # registers the built-in item types
from studio.people.permissions import Role, role_matches


class Share(Base):
    """One item of a project shared with a guest (migration 0002_3). Revoked shares are kept."""
    __tablename__ = "shares"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    item_type: Mapped[str]
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shared_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    shared_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    revoked_at: Mapped[dt.datetime | None]
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


def is_guest(role: Role | str | None) -> bool:
    """Whether an effective project role sees only shared items."""
    return role_matches(role, Role.client)


def _effective_role(db: DB, auth, project_id: uuid.UUID) -> str | None:
    if getattr(auth, "project_id", None) == project_id and auth.project_role is not None:
        return auth.project_role
    from studio.deps import project_access  # deps imports people.permissions; keep this module import-light
    found = project_access(db, auth, project_id)
    return found[1] if found else None


def visible(db: DB, auth, project_id: uuid.UUID, item_type: str, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among `ids` (items of `item_type` in `project_id`) the person may see."""
    ids = set(ids)
    role = _effective_role(db, auth, project_id)
    if role is None:
        return set()
    if not is_guest(role) or not ids:
        return ids
    shared = db.scalars(select(Share.item_id).where(
        Share.project_id == project_id, Share.user_id == auth.user.id, Share.item_type == item_type,
        Share.item_id.in_(ids), Share.revoked_at.is_(None))).all()
    return ids & set(shared)


def can_see(db: DB, auth, project_id: uuid.UUID, item_type: str, item_id: uuid.UUID) -> bool:
    return item_id in visible(db, auth, project_id, item_type, [item_id])


def revoke_all_for(db: DB, project_id: uuid.UUID, user_id: uuid.UUID, by: uuid.UUID | None = None) -> int:
    """Revoke every active share a person holds on a project. Returns how many were revoked."""
    return db.execute(update(Share).where(Share.project_id == project_id, Share.user_id == user_id,
                                          Share.revoked_at.is_(None))
                      .values(revoked_at=dt.datetime.now(dt.UTC), revoked_by=by)).rowcount
