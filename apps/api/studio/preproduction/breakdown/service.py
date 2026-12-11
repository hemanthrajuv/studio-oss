# SPDX-License-Identifier: AGPL-3.0-or-later
"""The breakdown stage: a `work_items` row of kind `breakdown` (upstream the script) whose versions hold
the merged breakdown JSON in `data` and its Markdown as the body, plus stable `breakdown_elements`.

Runs and hand changes both end in `write_version`, so every version is a self-contained snapshot of the
elements as they stood, made from the script version that was approved then (`based_on`).
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Project
from studio.preproduction import briefs
from studio.preproduction.breakdown import merge
from studio.preproduction.models import BreakdownElement, LibraryAsset
from studio.projects.errors import ApiError
from studio.writing import docs
from studio.writing.models import WorkItem, WorkVersion

KIND = "breakdown"
JOB = "preproduction.breakdown"
VERSION_ITEM = "breakdown_version"


def script_item(db: DB, project_id: uuid.UUID) -> WorkItem | None:
    return db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == "script",
                                            WorkItem.key == ""))


def approved_script(db: DB, project_id: uuid.UUID) -> WorkVersion | None:
    it = script_item(db, project_id)
    return db.get(WorkVersion, it.approved_version_id) if it is not None and it.approved_version_id else None


def require_script(db: DB, project_id: uuid.UUID) -> WorkVersion:
    v = approved_script(db, project_id)
    if v is None:
        raise ApiError(status.HTTP_409_CONFLICT, "script_not_approved", "Approve the script first.")
    return v


def item(db: DB, project_id: uuid.UUID) -> WorkItem | None:
    return db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == KIND,
                                            WorkItem.key == ""))


def ensure_item(db: DB, project: Project) -> WorkItem:
    return docs.ensure_item(db, project.company_id, project.id, KIND, "Breakdown", script_item(db, project.id))


def prompt(db: DB, project: Project, script: WorkVersion):
    """The breakdown prompt for this project now: the approved script, and on a re-run the latest
    breakdown with its open notes."""
    from studio.writing.service import film
    it = item(db, project.id)
    latest = docs.latest(db, it.id) if it is not None else None
    notes = [n.text for n in docs.open_notes(db, latest.id)] if latest is not None else []
    p = briefs.breakdown(film(db, project), script.body, latest.data if latest is not None else None, notes)
    return p, latest, notes


def write_version(db: DB, project: Project, it: WorkItem, els: list[BreakdownElement], base: dict,
                  audit: list[str], *, version_n: int, role: str, by_user_id: uuid.UUID | None = None,
                  by_model: bool = False, changes: str = "", lineage: dict | None = None,
                  notes_done=()) -> WorkVersion:
    data = merge.snapshot(els, base, audit)
    v = docs.add_version(db, it, briefs.breakdown_md(data, project.title), role=role, by_user_id=by_user_id,
                         by_model=by_model, changes=changes, data=data, lineage=lineage, notes_done=notes_done)
    assert v.n == version_n, (v.n, version_n)  # the item row is locked by add_version; numbers agree
    return v


def next_n(db: DB, it: WorkItem) -> int:
    db.execute(select(WorkItem.id).where(WorkItem.id == it.id).with_for_update())
    latest = docs.latest(db, it.id)
    return (latest.n if latest is not None else 0) + 1


def record_run(db: DB, project: Project, script: WorkVersion, model_data: dict, *, lineage: dict,
               notes_done=()) -> WorkVersion:
    """Merge one model breakdown onto the project's elements and write it as the next version."""
    it = ensure_item(db, project)
    n = next_n(db, it)
    m = merge.merge(db, project.company_id, project.id, model_data, script_version_id=script.id,
                    n_lines=briefs.line_count(script.body), version_n=n)
    audit = list(model_data.get("audit") or []) + m.audit
    lineage = {**lineage, "script_version_id": str(script.id), "merge_audit": m.audit}
    return write_version(db, project, it, m.live, model_data, audit, version_n=n,
                         role="revision" if n > 1 else "draft", by_model=True, lineage=lineage,
                         notes_done=notes_done)


# ---------------------------------------------------------------- hand changes

def latest_or_409(db: DB, project_id: uuid.UUID) -> tuple[WorkItem, WorkVersion]:
    it = item(db, project_id)
    latest = docs.latest(db, it.id) if it is not None else None
    if latest is None:
        raise ApiError(status.HTTP_409_CONFLICT, "no_breakdown", "Run the breakdown first.")
    return it, latest


def load_element(db: DB, project_id: uuid.UUID, eid: uuid.UUID) -> BreakdownElement:
    el = db.get(BreakdownElement, eid)
    if el is None or el.project_id != project_id:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "No such breakdown element.")
    return el


def _invalid(msg: str) -> ApiError:
    return ApiError(422, "invalid", msg)


def _set_lines(el: BreakdownElement, data: dict, n_lines: int, script_id: uuid.UUID) -> None:
    """A person's line link: `script_lines` for scenes and beats, `first_line` for the rest."""
    if el.kind in ("scene", "beat") and "script_lines" in data:
        lines = merge._pair(data["script_lines"]) if data["script_lines"] is not None else None
        if data["script_lines"] is not None and not merge.in_range(lines, n_lines):
            raise _invalid(f"Lines must be within the script (1–{n_lines}).")
    elif el.kind not in ("scene", "beat") and "first_line" in data:
        f = data["first_line"]
        lines = (f, f) if isinstance(f, int) else None
        if f is not None and not merge.in_range(lines, n_lines):
            raise _invalid(f"The line must be within the script (1–{n_lines}).")
    else:
        return
    el.line_start, el.line_end = lines if lines else (None, None)
    el.script_version_id = script_id if lines else None


def hand_change(db: DB, auth, project: Project, change, summary: str) -> WorkVersion:
    """Apply `change(el_list) -> None` under the breakdown lock and write a version by this person."""
    it, latest = latest_or_409(db, project.id)
    n = next_n(db, it)
    latest = docs.latest(db, it.id)
    change()
    db.flush()
    els = merge.live(db, project.id, latest.n)
    for e in els:
        e.last_version = n
    base = latest.data or {}
    v = write_version(db, project, it, els, base, list(base.get("audit") or []), version_n=n, role="hand",
                      by_user_id=auth.user.id, changes=summary)
    return v


def add_element(db: DB, auth, project: Project, kind: str, data: dict, parent_key: str | None) -> tuple[BreakdownElement, WorkVersion]:
    script = require_script(db, project.id)
    key = merge.key_of(kind, data)
    if not key:
        raise _invalid("A scene or beat needs an id; a character, location or prop needs a name.")
    if kind == "beat" and not parent_key:
        raise _invalid("A beat needs its scene (parent_key).")
    holder: dict[str, BreakdownElement] = {}

    def change() -> None:
        el = db.scalar(select(BreakdownElement).where(BreakdownElement.project_id == project.id,
                                                      BreakdownElement.kind == kind, BreakdownElement.key == key))
        if el is not None and not el.removed:
            raise ApiError(status.HTTP_409_CONFLICT, "exists", f"{merge.label(kind, data, key)} is already in the breakdown.")
        if el is None:
            el = BreakdownElement(company_id=project.company_id, project_id=project.id, kind=kind, key=key,
                                  model_data={}, overrides={}, origin="you", created_by=auth.user.id,
                                  parent_key=parent_key, position=_end(db, project.id, kind))
            db.add(el)
        el.removed = False
        el.origin = "you"  # added (or restored) by a person: kept whatever later runs propose
        el.overrides = {**(el.overrides or {}), **data}
        if parent_key:
            el.parent_key = parent_key
        db.flush()
        _set_lines(el, data, briefs.line_count(script.body), script.id)
        holder["el"] = el

    v = hand_change(db, auth, project, change, f"Added {merge.label(kind, data, key).lower()}")
    return holder["el"], v


def _end(db: DB, project_id: uuid.UUID, kind: str) -> int:
    from sqlalchemy import func
    return (db.scalar(select(func.max(BreakdownElement.position)).where(
        BreakdownElement.project_id == project_id, BreakdownElement.kind == kind)) or 0) + 1


def edit_element(db: DB, auth, project: Project, el: BreakdownElement, data: dict | None,
                 asset_id: uuid.UUID | None, set_asset: bool) -> WorkVersion:
    script = require_script(db, project.id)
    if el.removed:
        raise ApiError(status.HTTP_409_CONFLICT, "removed", "That element was removed; add it again to restore it.")
    if set_asset and asset_id is not None:
        a = db.get(LibraryAsset, asset_id)
        if a is None or (a.project_id is not None and a.project_id != project.id):
            raise _invalid("No such asset.")
        if el.kind in ("scene", "beat") or a.kind != el.kind:
            raise _invalid(f"A {el.kind} can only be linked to a {el.kind} asset.")
    clean = {k: v for k, v in (data or {}).items() if k != "id"}

    def change() -> None:
        if clean:
            el.overrides = {**(el.overrides or {}), **clean}
            _set_lines(el, clean, briefs.line_count(script.body), script.id)
        if set_asset:
            el.asset_id = asset_id

    what = "relinked" if set_asset and not clean else "edited"
    return hand_change(db, auth, project, change, f"{what.title()} {merge.label(el.kind, el.data, el.key).lower()}")


def remove_element(db: DB, auth, project: Project, el: BreakdownElement) -> WorkVersion:
    require_script(db, project.id)
    if el.removed:
        raise ApiError(status.HTTP_409_CONFLICT, "removed", "That element is already removed.")

    def change() -> None:
        el.removed = True
        if el.kind == "scene":  # its beats go with it
            for b in db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == project.id,
                                                               BreakdownElement.kind == "beat",
                                                               BreakdownElement.parent_key == el.key)):
                b.removed = True

    return hand_change(db, auth, project, change, f"Removed {merge.label(el.kind, el.data, el.key).lower()}")


# ---------------------------------------------------------------- reads

def element_out(e: BreakdownElement) -> dict[str, Any]:
    return {"id": str(e.id), "kind": e.kind, "key": e.key, "parent_key": e.parent_key, "position": e.position,
            "data": merge.effective(e), "overridden": sorted((e.overrides or {}).keys()), "origin": e.origin,
            "removed": e.removed, "asset_id": str(e.asset_id) if e.asset_id else None,
            "script_version_id": str(e.script_version_id) if e.script_version_id else None,
            "line_start": e.line_start, "line_end": e.line_end,
            "first_version": e.first_version, "last_version": e.last_version}
