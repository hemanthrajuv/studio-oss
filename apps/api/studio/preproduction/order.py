# SPDX-License-Identifier: AGPL-3.0-or-later
"""Film order: scenes in breakdown order, then shots by position (codes break ties). Archived shots
are left out."""
from __future__ import annotations

import uuid

from sqlalchemy import and_, select
from sqlalchemy.orm import Session as DB

from studio.preproduction.models import BreakdownElement, Shot

LAST = 1 << 30


def film_order(db: DB, project_id: uuid.UUID, for_update: bool = False) -> list[Shot]:
    scene = BreakdownElement
    q = (select(Shot).outerjoin(scene, and_(scene.id == Shot.scene_element_id, scene.kind == "scene"))
         .where(Shot.project_id == project_id, Shot.archived_at.is_(None))
         .order_by(scene.position.nulls_last(), Shot.position, Shot.code))
    if for_update:
        q = q.with_for_update(of=Shot)
    return list(db.scalars(q))
