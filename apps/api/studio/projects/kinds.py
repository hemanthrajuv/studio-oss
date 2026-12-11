# SPDX-License-Identifier: AGPL-3.0-or-later
"""The closed list of stage kinds, in canonical order.

Features find "their" stage by kind, never by name or position: a project may rename, reorder or remove
stages, but a stage's kind never changes.
"""
from __future__ import annotations

STAGE_KINDS: tuple[str, ...] = (
    "premise", "script", "breakdown", "preproduction", "music",
    "references", "generation", "review", "edit", "delivery",
)

KIND_ORDER: dict[str, int] = {k: i for i, k in enumerate(STAGE_KINDS)}


def is_kind(kind: str) -> bool:
    return kind in KIND_ORDER
