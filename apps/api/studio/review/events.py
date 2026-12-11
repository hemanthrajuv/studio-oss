# SPDX-License-Identifier: AGPL-3.0-or-later
"""Review events other changes subscribe to (learning-loop listens for flags).

    @events.on("flag_created")
    def learn(payload: dict) -> None: ...

Events fire after the recording transaction commits, in the request's thread. A failing subscriber is
logged, never fatal. Payloads hold plain values (ids as strings), never ORM rows.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session as DB

log = logging.getLogger("studio.review")

NAMES = ("verdict_recorded", "flag_created", "check_finished")
_SUBSCRIBERS: dict[str, list[Callable[[dict[str, Any]], None]]] = {n: [] for n in NAMES}


def on(name: str, fn: Callable[[dict[str, Any]], None] | None = None):
    if name not in _SUBSCRIBERS:
        raise ValueError(f"unknown review event {name!r} (events: {', '.join(NAMES)})")

    def add(f):
        if f not in _SUBSCRIBERS[name]:
            _SUBSCRIBERS[name].append(f)
        return f
    return add(fn) if fn is not None else add


def off(name: str, fn: Callable[[dict[str, Any]], None]) -> None:
    if fn in _SUBSCRIBERS.get(name, []):
        _SUBSCRIBERS[name].remove(fn)


def emit(name: str, payload: dict[str, Any]) -> None:
    for fn in list(_SUBSCRIBERS[name]):
        try:
            fn(payload)
        except Exception:  # noqa: BLE001 - a subscriber never breaks the review that fired it
            log.exception("review %s subscriber %s failed", name, getattr(fn, "__name__", fn))


def after_commit(db: DB, name: str, payload: dict[str, Any]) -> None:
    """Fire `name` once the session's current transaction commits (nothing fires on rollback)."""
    event.listen(db, "after_commit", lambda _s: emit(name, payload), once=True)
