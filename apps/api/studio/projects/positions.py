# SPDX-License-Identifier: AGPL-3.0-or-later
"""Board order: a numeric position per task inside its stage column.

A card dropped between two others takes the midpoint of their positions. When the gap gets too small
for another midpoint (under MIN_GAP), the column is renumbered with even spacing first. Pure functions;
the task service applies the results.
"""
from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

STEP = Decimal(1024)
MIN_GAP = Decimal("0.000001")


def evenly(count: int) -> list[Decimal]:
    """Fresh, evenly spaced positions for a column of `count` cards."""
    return [STEP * (i + 1) for i in range(count)]


def between(before: Decimal | None, after: Decimal | None) -> Decimal | None:
    """The position for a card placed between `before` and `after` (None = column edge), or None
    when the gap is too small and the column must be renumbered first."""
    if before is None and after is None:
        return STEP
    if before is None:
        return after / 2 if after > MIN_GAP * 2 else None
    if after is None:
        return before + STEP
    if after - before < MIN_GAP * 2:
        return None
    return (before + after) / 2


def place(column: Sequence[tuple[object, Decimal]], index: int,
          ) -> tuple[Decimal, dict[object, Decimal]]:
    """Where a card goes when dropped at `index` of `column` (the other cards' (id, position),
    in order, without the moved card).

    Returns the new card's position and the positions of any cards that had to be renumbered
    (empty when a midpoint fitted).
    """
    index = max(0, min(index, len(column)))
    before = column[index - 1][1] if index > 0 else None
    after = column[index][1] if index < len(column) else None
    pos = between(before, after)
    if pos is not None:
        return pos, {}
    fresh = evenly(len(column) + 1)
    renumbered: dict[object, Decimal] = {}
    for i, (card_id, _) in enumerate(column):
        renumbered[card_id] = fresh[i if i < index else i + 1]
    return fresh[index], renumbered
