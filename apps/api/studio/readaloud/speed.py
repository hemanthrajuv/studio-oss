# SPDX-License-Identifier: AGPL-3.0-or-later
"""A person's reading speed (users.read_speed): their last chosen speed, the same on every device."""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session as DB

MIN_SPEED = 0.5
MAX_SPEED = 2.0


def get_read_speed(db: DB, user_id: uuid.UUID) -> float:
    v = db.scalar(text("select read_speed from users where id = :u"), {"u": user_id})
    return float(v) if v is not None else 1.0


def set_read_speed(db: DB, user_id: uuid.UUID, speed: float) -> float:
    """Store the speed (rounded to 0.05). ValueError outside 0.5-2x."""
    if not (MIN_SPEED <= speed <= MAX_SPEED):
        raise ValueError(f"Reading speed must be between {MIN_SPEED}x and {MAX_SPEED}x.")
    value = (Decimal(str(speed)) * 20).quantize(Decimal(1)) / 20
    db.execute(text("update users set read_speed = :s where id = :u"), {"s": value, "u": user_id})
    return float(value)
