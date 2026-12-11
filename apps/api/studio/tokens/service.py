# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing, listing and revoking API tokens.

A token is `stu_` + 43 base62 characters (32 random bytes). Only its sha256 is stored, with the first 8
characters (`prefix`) for recognising it in lists. The value is returned once, by `create()`.
Removing a member revokes their tokens (an ORM subscriber on membership deletes, installed by `install()`);
authentication also needs a current membership, so a removed member's token stops even before that.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session as DB

from studio.tokens.models import ApiToken
from studio.tokens.scopes import SCOPES

PREFIX = "stu_"
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BODY_LEN = 43  # 62**43 > 2**256: every 32-byte value fits
SHOWN = 8


def _base62(n: int) -> str:
    out = []
    while n:
        n, r = divmod(n, 62)
        out.append(ALPHABET[r])
    return "".join(reversed(out)).rjust(BODY_LEN, "0")


def new_value() -> str:
    return PREFIX + _base62(int.from_bytes(secrets.token_bytes(32), "big"))


def looks_like_token(value: str) -> bool:
    return (value.startswith(PREFIX) and len(value) == len(PREFIX) + BODY_LEN
            and all(c in ALPHABET for c in value[len(PREFIX):]))


def hash_value(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def create(db: DB, *, company_id: uuid.UUID, user_id: uuid.UUID, name: str, scopes: list[str],
           project_id: uuid.UUID | None = None, expires_at: dt.datetime | None = None) -> tuple[ApiToken, str]:
    """A new token row and its value (the only time the value exists outside the caller)."""
    wanted = [s for s in SCOPES if s in set(scopes)]
    value = new_value()
    row = ApiToken(company_id=company_id, user_id=user_id, name=name.strip(), prefix=value[:SHOWN],
                   token_hash=hash_value(value), scopes=wanted, project_id=project_id, expires_at=expires_at)
    db.add(row)
    db.flush()
    db.refresh(row)
    return row, value


def visible(db: DB, user_id: uuid.UUID, everyone: bool) -> list[ApiToken]:
    q = select(ApiToken).order_by(ApiToken.created_at.desc())
    if not everyone:
        q = q.where(ApiToken.user_id == user_id)
    return list(db.scalars(q))


def revoke(db: DB, token: ApiToken, by: uuid.UUID | None) -> ApiToken:
    if token.revoked_at is None:
        token.revoked_at, token.revoked_by = now(), by
        db.flush()
    return token


def state(token: ApiToken) -> str:
    if token.revoked_at is not None:
        return "revoked"
    if token.expires_at is not None and token.expires_at <= now():
        return "expired"
    return "active"


def _revoke_member_tokens(mapper, connection, target) -> None:
    """Membership deleted: revoke that person's tokens in the workspace, in the same transaction."""
    connection.execute(text("update api_tokens set revoked_at = now() "
                            "where company_id = :c and user_id = :u and revoked_at is null"),
                       {"c": target.company_id, "u": target.user_id})


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    from studio.db.models import Membership
    event.listen(Membership, "after_delete", _revoke_member_tokens)
    _installed = True

