# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generation events other changes subscribe to.

`output_completed(kind, id)` fires after an output is stored and linked (a keyframe here; takes and audio
clips from takes-and-edits). review-and-approval subscribes to run its automatic checks. Subscribers run in
the storing transaction's thread after the row is linked; a failing subscriber is logged, never fatal.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger("studio.generation")

_OUTPUT_COMPLETED: list[Callable[[str, Any], None]] = []


def on_output_completed(fn: Callable[[str, Any], None]) -> Callable[[str, Any], None]:
    if fn not in _OUTPUT_COMPLETED:
        _OUTPUT_COMPLETED.append(fn)
    return fn


def off_output_completed(fn: Callable[[str, Any], None]) -> None:
    if fn in _OUTPUT_COMPLETED:
        _OUTPUT_COMPLETED.remove(fn)


def output_completed(kind: str, item_id: Any) -> None:
    for fn in list(_OUTPUT_COMPLETED):
        try:
            fn(kind, item_id)
        except Exception:  # noqa: BLE001 - a subscriber never breaks the run that stored the output
            log.exception("output_completed subscriber %s failed for %s %s", getattr(fn, "__name__", fn), kind,
                          item_id)
