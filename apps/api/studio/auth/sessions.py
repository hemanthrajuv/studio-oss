# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-side sessions. The cookie holds a random token; the database holds only its sha256."""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session as DB

from studio.config import get_settings
from studio.db.models import Session

COOKIE = "studio_session"
TOUCH_EVERY = dt.timedelta(minutes=1)  # sliding expiry is refreshed at most this often


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def lifetime() -> dt.timedelta:
    return dt.timedelta(days=get_settings().session_days)


def create(db: DB, user_id: uuid.UUID, company_id: uuid.UUID | None,
           org_id: uuid.UUID | None) -> tuple[str, Session]:
    token = secrets.token_urlsafe(32)
    row = Session(user_id=user_id, token_hash=_hash(token), csrf_token=secrets.token_urlsafe(32),
                  active_company_id=company_id, active_org_id=org_id, expires_at=_now() + lifetime())
    db.add(row)
    db.flush()
    return token, row


def lookup(db: DB, token: str | None) -> Session | None:
    """The live session for a cookie token, with its idle expiry slid forward; None if expired."""
    if not token:
        return None
    row = db.scalar(select(Session).where(Session.token_hash == _hash(token)))
    if row is None:
        return None
    now = _now()
    if row.expires_at <= now:
        db.delete(row)
        return None
    row.touched = now - row.last_seen_at >= TOUCH_EVERY  # type: ignore[attr-defined]
    if row.touched:  # type: ignore[attr-defined]
        row.last_seen_at = now
        row.expires_at = now + lifetime()
    return row


def revoke(db: DB, session_id: uuid.UUID) -> None:
    db.execute(delete(Session).where(Session.id == session_id))


def revoke_all(db: DB, user_id: uuid.UUID) -> int:
    return db.execute(delete(Session).where(Session.user_id == user_id)).rowcount


def set_active(db: DB, session_id: uuid.UUID, company_id: uuid.UUID, org_id: uuid.UUID) -> None:
    db.execute(update(Session).where(Session.id == session_id)
               .values(active_company_id=company_id, active_org_id=org_id))
