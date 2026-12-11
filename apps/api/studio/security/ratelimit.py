# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rate limits (open-source-release 4.2) beside the ones that already existed: sign-in (10 failures per email
in 15 minutes, auth/routes.py) and API/MCP tokens (agent guard, per token per minute, agent/guard.py).

- Uploads: at most `UPLOADS` files and `UPLOAD_BYTES` bytes per person per `UPLOAD_WINDOW`, counted from
  their `assets` rows, so every API process sees the same count.
- Client review links: at most `LINK_SESSIONS` guest sessions opened on one link per `LINK_WINDOW`
  (counted from `client_link_sessions`), and at most `GUEST_COMMENTS` comments per guest session per
  `GUEST_WINDOW` (counted from `review_comments`).
- Unknown review-link tokens: at most `BAD_TOKENS` misses per client (an exact IPv4 address, an IPv6 /64) per
  `BAD_TOKEN_WINDOW`, checked before the lookup (only the guessing client waits; a neighbour behind the same
  IPv4 NAT does not). After a miss, past `BAD_TOKENS_NETWORK` misses from its network (IPv4 /24, IPv6 /48) or `BAD_TOKENS_ALL` from all networks, the miss answers 429 instead of 404;
  those ceilings never refuse a valid token, so guessing cannot lock out someone holding a real link, and
  rotating a spoofed forwarded address does not get past them. Misses leave no row to count, so this is kept
  in process memory (per API process), with at most `MAX_ADDRESSES` keys per table. The client address is the
  socket peer, or what uvicorn takes from `X-Forwarded-For` for the proxies in `FORWARDED_ALLOW_IPS`; an
  IPv4-mapped IPv6 address counts as its IPv4 address.

The row-counting limits are checked before the row is written, so a person's concurrent requests can each pass
the same count: the overshoot is at most the number running at once. They are abuse ceilings, not quotas.

A refusal is 429 `{"error": "rate_limited", "retry_after": seconds}`, naming no other person, link or token.
"""
from __future__ import annotations

import collections
import datetime as dt
import ipaddress
import threading
import time
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.projects.errors import ApiError

UPLOADS, UPLOAD_BYTES, UPLOAD_WINDOW = 200, 20 * (1 << 30), dt.timedelta(hours=1)
LINK_SESSIONS, LINK_WINDOW = 30, dt.timedelta(minutes=10)
GUEST_COMMENTS, GUEST_WINDOW = 30, dt.timedelta(minutes=1)
BAD_TOKENS, BAD_TOKEN_WINDOW = 20, 600.0
BAD_TOKENS_NETWORK, BAD_TOKENS_ALL, MAX_ADDRESSES = 100, 1000, 10_000


class RateLimited(ApiError):
    def __init__(self, what: str, retry_after: int):
        super().__init__(429, "rate_limited", f"Too many {what}. Try again in {retry_after} s.",
                         retry_after=retry_after)


def _retry(window: dt.timedelta) -> int:
    return max(1, int(window.total_seconds()))


def check_upload(db: Session, user_id: uuid.UUID, size: int) -> None:
    """Before storing an upload of `size` bytes by this person."""
    n, used = db.execute(text(
        "select count(*), coalesce(sum(size), 0) from assets where created_by = :u and created_at > now() - :w"),
        {"u": user_id, "w": UPLOAD_WINDOW}).one()
    if n >= UPLOADS or used + size > UPLOAD_BYTES:
        raise RateLimited("uploads", _retry(UPLOAD_WINDOW))


def check_link_session(db: Session, link_id: uuid.UUID) -> None:
    """Before opening another guest session on a review link."""
    n = db.execute(text("select count(*) from client_link_sessions where link_id = :l and created_at > now() - :w"),
                   {"l": link_id, "w": LINK_WINDOW}).scalar()
    if n >= LINK_SESSIONS:
        raise RateLimited("review sessions on this link", _retry(LINK_WINDOW))


def check_guest_comment(db: Session, session_id: uuid.UUID) -> None:
    """Before a guest's comment."""
    n = db.execute(text("select count(*) from review_comments where author_link_session_id = :s "
                        "and created_at > now() - :w"), {"s": session_id, "w": GUEST_WINDOW}).scalar()
    if n >= GUEST_COMMENTS:
        raise RateLimited("comments", _retry(GUEST_WINDOW))


_misses: dict[str, collections.deque] = {}   # exact address -> miss times
_nets: dict[str, collections.deque] = {}     # network -> miss times
_all: collections.deque = collections.deque()
_lock = threading.Lock()


def _prune(q: collections.deque, now: float) -> None:
    while q and now - q[0] > BAD_TOKEN_WINDOW:
        q.popleft()


def _address(client: str) -> str:
    """The key of one client: an IPv4 address as it is (an IPv4-mapped IPv6 address is its IPv4 address), an
    IPv6 address as its /64, which normally belongs to one subscriber, so rotating within it does not help."""
    try:
        ip = ipaddress.ip_address(client)
    except ValueError:
        return client
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _network(address: str) -> str:
    """The wider network of a client key: IPv4 /24, IPv6 /48."""
    try:
        net = ipaddress.ip_network(address, strict=False)
    except ValueError:
        return address
    return str(net.supernet(new_prefix=24 if net.version == 4 else 48))


def _record(table: dict, key: str, now: float) -> int:
    """Add a miss under key, keeping the table bounded; the key's count in the window."""
    q = table.get(key)
    if q is None:
        if len(table) >= MAX_ADDRESSES:  # drop the keys whose newest miss is oldest
            for k in sorted(table, key=lambda k: table[k][-1] if table[k] else 0)[:len(table) // 10 + 1]:
                del table[k]
        q = table[key] = collections.deque()
    _prune(q, now)
    q.append(now)
    return len(q)


def check_token_misses(client: str) -> None:
    """Before resolving a review-link token: this exact address's misses. Only the address that made the
    misses waits, so guessing from a shared network cannot lock out someone holding a real link."""
    client = _address(client)
    now = time.monotonic()
    with _lock:
        q = _misses.get(client)
        if q is None:
            return
        _prune(q, now)
        if not q:
            del _misses[client]
        elif len(q) >= BAD_TOKENS:
            raise RateLimited("attempts with an unknown link", max(1, int(BAD_TOKEN_WINDOW - (now - q[0]))))


def token_missed(client: str) -> None:
    """After a token was not found. Past the per-network or overall ceiling the miss answers 429 instead of the
    caller's 404; these ceilings apply only to misses, so a valid token is never refused by them."""
    address = _address(client)
    now = time.monotonic()
    with _lock:
        _record(_misses, address, now)
        in_network = _record(_nets, _network(address), now)
        _prune(_all, now)
        _all.append(now)
        over = in_network > BAD_TOKENS_NETWORK or len(_all) > BAD_TOKENS_ALL
    if over:
        raise RateLimited("attempts with an unknown link", max(1, int(BAD_TOKEN_WINDOW)))


def reset() -> None:
    """Tests only: forget the in-memory misses."""
    with _lock:
        _misses.clear()
        _nets.clear()
        _all.clear()
