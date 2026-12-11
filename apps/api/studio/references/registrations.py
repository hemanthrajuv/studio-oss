# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `reference` share item type and its activity link (title, url)."""
from __future__ import annotations

import types
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.projects import activity
from studio.references.models import Reference

REFERENCE = "reference"


def _uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    return db.scalar(select(Reference.id).where(Reference.id == item_id,
                                                Reference.project_id == project_id)) is not None


def _links(db: DB, project, ids):
    rows = db.scalars(select(Reference).where(Reference.project_id == project.id, Reference.id.in_(_uuids(ids))))
    return {str(r.id): (r.title or "Reference picture", f"/p/{project.id}/references?ref={r.id}", False)
            for r in rows}


if REFERENCE not in ITEM_TYPES:
    register_item_type(REFERENCE, _exists)
try:
    activity.register_link(REFERENCE, _links)
except ValueError:
    pass


# ---------------------------------------------------------------- research on card approval

def _card_approved(db: DB, it, v, by) -> None:
    """Approving a character, location or prop card starts research for its asset, unless research
    for that asset is already queued or running."""
    from studio.db.models import Project
    from studio.preproduction.models import LibraryAsset
    from studio.references import service
    if it.key.split(":", 1)[0] not in service.KINDS:
        return
    asset = db.scalar(select(LibraryAsset).where(LibraryAsset.card_item_id == it.id))
    if asset is None:
        return
    project = db.get(Project, it.project_id)
    run = service.start(db, project, asset, "", by)
    if run is not None:
        activity.record(db, types.SimpleNamespace(user_id=by, via="system"), project.id, "started",
                        "library_asset", asset.id, f"Research started for {service.asset_title(asset)}",
                        {"run_id": str(run.id), "job_id": str(run.job_id), "trigger": "card approved"})


def _register_hook() -> None:
    from studio.writing import docs
    docs.on_approved("card", _card_approved)


_register_hook()
