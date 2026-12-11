# SPDX-License-Identifier: AGPL-3.0-or-later
"""What pre-production plugs into other changes at import time: the `library.manage` permission, the
share item types `shot`, `library_asset`, `music_track` (and `reference`, from studio.references) with
their activity links (title, url)."""
from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DB

from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.people.permissions import MANAGERS, PERMISSIONS, register
from studio.preproduction.models import LibraryAsset, MusicTrack, ProjectAsset, Shot
from studio.projects import activity

LIBRARY_MANAGE = "library.manage"
if LIBRARY_MANAGE not in PERMISSIONS:  # tests re-import modules; the table is process-wide
    register(LIBRARY_MANAGE, MANAGERS, "Make a character, location or prop available to every project.")

SHOT = "shot"
LIBRARY_ASSET = "library_asset"
MUSIC_TRACK = "music_track"


def uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _shot_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    return db.scalar(select(Shot.id).where(Shot.id == item_id, Shot.project_id == project_id)) is not None


def _track_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    return db.scalar(select(MusicTrack.id).where(MusicTrack.id == item_id,
                                                 MusicTrack.project_id == project_id)) is not None


def _asset_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """A library asset belongs to a project when it is the project's own or the project uses it."""
    used = select(ProjectAsset.asset_id).where(ProjectAsset.project_id == project_id)
    return db.scalar(select(LibraryAsset.id).where(
        LibraryAsset.id == item_id,
        or_(LibraryAsset.project_id == project_id, LibraryAsset.id.in_(used)))) is not None


for _name, _fn in ((SHOT, _shot_exists), (LIBRARY_ASSET, _asset_exists), (MUSIC_TRACK, _track_exists)):
    if _name not in ITEM_TYPES:
        register_item_type(_name, _fn)


def _shot_links(db: DB, project, ids):
    rows = db.scalars(select(Shot).where(Shot.project_id == project.id, Shot.id.in_(uuids(ids))))
    return {str(s.id): (f"Shot {s.code}", f"/p/{project.id}/shots?shot={s.id}", s.archived_at is not None)
            for s in rows}


def _asset_links(db: DB, project, ids):
    rows = db.scalars(select(LibraryAsset).where(LibraryAsset.id.in_(uuids(ids))))
    return {str(a.id): (a.name + (f" ({a.state})" if a.state else ""), f"/p/{project.id}/assets/{a.id}",
                        a.archived_at is not None) for a in rows}


def _track_links(db: DB, project, ids):
    rows = db.scalars(select(MusicTrack).where(MusicTrack.project_id == project.id,
                                               MusicTrack.id.in_(uuids(ids))))
    return {str(t.id): (t.title or "Music track", f"/p/{project.id}/music?track={t.id}", False) for t in rows}


for _name, _fn in ((SHOT, _shot_links), (LIBRARY_ASSET, _asset_links), (MUSIC_TRACK, _track_links)):
    try:
        activity.register_link(_name, _fn)
    except ValueError:
        pass  # already registered by an earlier import


# ---------------------------------------------------------------- breakdown versions

BREAKDOWN_VERSION = "breakdown_version"


def _breakdown_version_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    from studio.writing.models import WorkItem, WorkVersion
    return db.scalar(select(WorkVersion.id).join(WorkItem, WorkItem.id == WorkVersion.item_id).where(
        WorkVersion.id == item_id, WorkVersion.project_id == project_id, WorkItem.kind == "breakdown")) is not None


def _breakdown_links(db: DB, project, ids):
    from studio.writing.models import WorkVersion
    rows = db.scalars(select(WorkVersion).where(WorkVersion.project_id == project.id,
                                                WorkVersion.id.in_(uuids(ids))))
    return {str(v.id): (f"Breakdown v{v.n}", f"/p/{project.id}/breakdown?v={v.id}", False) for v in rows}


if BREAKDOWN_VERSION not in ITEM_TYPES:
    register_item_type(BREAKDOWN_VERSION, _breakdown_version_exists)
try:
    activity.register_link(BREAKDOWN_VERSION, _breakdown_links)
except ValueError:
    pass

# development-stages' version routes (read, notes, approve) look a version's share item type up by
# its item kind; breakdown versions go through those routes, so the kind is added to that map.
from studio.writing import service as _writing_service  # noqa: E402

_writing_service.VERSION_ITEM_TYPE.setdefault("breakdown", BREAKDOWN_VERSION)
