# SPDX-License-Identifier: AGPL-3.0-or-later
"""Item types that can be shared with a guest. Each feature registers its own at import time with a
function telling whether an item of that type exists in a given project."""
from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

Exists = Callable[[DB, uuid.UUID, uuid.UUID], bool]  # (db, project_id, item_id) -> bool
ITEM_TYPES: dict[str, Exists] = {}


class DuplicateItemType(ValueError):
    pass


def register_item_type(name: str, exists: Exists) -> str:
    if name in ITEM_TYPES:
        raise DuplicateItemType(f"item type {name!r} is already registered")
    ITEM_TYPES[name] = exists
    return name


def item_exists(db: DB, item_type: str, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    check = ITEM_TYPES.get(item_type)
    return check is not None and check(db, project_id, item_id)


def _asset_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    from studio.db.models import Asset
    return db.scalar(select(Asset.id).where(Asset.id == item_id, Asset.project_id == project_id)) is not None


ASSET = register_item_type("asset", _asset_exists)
