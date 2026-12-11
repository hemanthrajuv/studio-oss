# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signed media URLs: /api/media/{asset_id}.{expires}.{signature}.

The signature is HMAC-SHA256 over "{asset_id}.{expires}" with STUDIO_SECRET_KEY, so a URL names one
object and stops working at `expires` (unix seconds); changing any part breaks the signature.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid

from studio.config import get_settings

PREFIX = "/api/media/"


def _sig(asset_id: str, expires: int) -> str:
    key = get_settings().secret_key.encode()
    mac = hmac.new(key, f"media:{asset_id}.{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def sign(asset_id: uuid.UUID | str, seconds: int | None = None, now: float | None = None) -> tuple[str, int]:
    seconds = min(seconds or get_settings().media_url_seconds, 3600)  # never longer than an hour
    expires = int((now or time.time()) + seconds)
    token = f"{asset_id}.{expires}.{_sig(str(asset_id), expires)}"
    return PREFIX + token, expires


def verify(token: str, now: float | None = None) -> tuple[uuid.UUID, int] | None:
    """(asset_id, expires) for a valid, unexpired token; None otherwise."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    asset_id, expires_s, sig = parts
    try:
        aid, expires = uuid.UUID(asset_id), int(expires_s)
    except ValueError:
        return None
    if str(aid) != asset_id or not hmac.compare_digest(sig, _sig(asset_id, expires)):
        return None
    if expires <= (now or time.time()):
        return None
    return aid, expires
