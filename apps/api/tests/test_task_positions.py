# SPDX-License-Identifier: AGPL-3.0-or-later
"""Board positions: midpoint inserts and renumbering when the gap gets small (pure)."""
from decimal import Decimal

from studio.projects import positions as P


def test_empty_column_and_edges():
    assert P.place([], 0) == (P.STEP, {})
    col = [("a", Decimal(1024)), ("b", Decimal(2048))]
    assert P.place(col, 0)[0] == Decimal(512)
    assert P.place(col, 1)[0] == Decimal(1536)
    assert P.place(col, 2)[0] == Decimal(3072)
    assert P.place(col, 99)[0] == Decimal(3072)  # clamps past the end


def test_sixty_inserts_at_one_spot_stay_ordered():
    col = [("first", Decimal(1024)), ("last", Decimal(2048))]
    renumbers = 0
    for n in range(60):
        pos, renumbered = P.place(col, 1)
        if renumbered:
            renumbers += 1
            col = [(cid, renumbered[cid]) for cid, _ in col]
        col.insert(1, (f"t{n}", pos))
        positions = [p for _, p in col]
        assert positions == sorted(positions) and len(set(positions)) == len(positions)
    assert col[0][0] == "first" and col[-1][0] == "last" and col[1][0] == "t59"
    assert renumbers >= 1  # 60 halvings of 1024 fall under the minimum gap


def test_renumber_keeps_order_around_the_new_card():
    col = [("a", Decimal("1")), ("b", Decimal("1.0000001")), ("c", Decimal(5))]
    pos, renumbered = P.place(col, 1)
    assert renumbered == {"a": Decimal(1024), "b": Decimal(3072), "c": Decimal(4096)}
    assert pos == Decimal(2048)
