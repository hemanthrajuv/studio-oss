# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the writing stages plug into other changes, at import time: share item types, activity links,
and the premise gate (Gate A) requirement, snapshot, current versions, next steps and stage items.
The script gate (Gate B) and critique registrations live with the script module."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.projects import activity, registry
from studio.writing import docs
from studio.writing.models import Idea, StoryFact, WorkItem, WorkVersion
from studio.writing.service import CRITIQUE, IDEA, PREMISE_VERSION, SCRIPT_VERSION, STORY_FACT, chosen_idea


def _uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _version_exists(kind: str):
    def check(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        return db.scalar(select(WorkVersion.id).join(WorkItem, WorkItem.id == WorkVersion.item_id).where(
            WorkVersion.id == item_id, WorkVersion.project_id == project_id, WorkItem.kind == kind)) is not None
    return check


def _critique_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    # the critiques table belongs to the script module's migration (0004_3); read it by name
    return db.scalar(text("SELECT 1 FROM critiques WHERE id = :i AND project_id = :p"),
                     {"i": item_id, "p": project_id}) is not None


def _row_exists(model):
    def check(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        return db.scalar(select(model.id).where(model.id == item_id, model.project_id == project_id)) is not None
    return check


for _name, _fn in ((PREMISE_VERSION, _version_exists("premise")), (SCRIPT_VERSION, _version_exists("script")),
                   (CRITIQUE, _critique_exists), (STORY_FACT, _row_exists(StoryFact)), (IDEA, _row_exists(Idea))):
    if _name not in ITEM_TYPES:  # tests re-import modules; the registry is process-wide
        register_item_type(_name, _fn)


# ---------------------------------------------------------------- activity links

def _version_links(page: str):
    def links(db: DB, project, ids):
        rows = db.scalars(select(WorkVersion).where(WorkVersion.project_id == project.id,
                                                    WorkVersion.id.in_(_uuids(ids))))
        return {str(v.id): (f"{page.title()} v{v.n}", f"/p/{project.id}/{page}?v={v.id}", False) for v in rows}
    return links


def _fact_links(db: DB, project, ids):
    rows = db.scalars(select(StoryFact).where(StoryFact.project_id == project.id, StoryFact.id.in_(_uuids(ids))))
    return {str(f.id): (f.text[:80], f"/p/{project.id}/facts", False) for f in rows}


def _idea_links(db: DB, project, ids):
    rows = db.scalars(select(Idea).where(Idea.project_id == project.id, Idea.id.in_(_uuids(ids))))
    return {str(i.id): (i.text[:80], f"/p/{project.id}/brainstorm", False) for i in rows}


for _name, _fn in ((PREMISE_VERSION, _version_links("premise")), (SCRIPT_VERSION, _version_links("script")),
                   (STORY_FACT, _fact_links), (IDEA, _idea_links)):
    try:
        activity.register_link(_name, _fn)
    except ValueError:
        pass  # already registered by an earlier import


# ---------------------------------------------------------------- Gate A (premise)

def _premise(db: DB, project) -> WorkItem | None:
    try:
        return docs.item(db, project.id, "premise")
    except docs.NotFound:
        return None


@registry.gate_requirement("premise")
def premise_requirement(db: DB, project) -> list[str]:
    it = _premise(db, project)
    return [] if it is not None and it.approved_version_id else ["The premise has an approved version."]


def premise_versions(db: DB, project) -> dict[str, str]:
    it = _premise(db, project)
    if it is None or it.approved_version_id is None:
        return {}
    return {f"premise:{it.id}": str(it.approved_version_id)}


# Snapshot only: with no current_versions registered, registry.current() falls back to the snapshot
# functions, which is the same answer (the approved version now) and composes with other registrants.
registry.gate_snapshot("premise", premise_versions)


@registry.stage_items("premise")
def premise_items(db: DB, project) -> list[str]:
    it = _premise(db, project)
    if it is None:
        return []
    n = db.scalar(select(func.count()).select_from(WorkVersion).where(WorkVersion.item_id == it.id)) or 0
    return [f"{n} premise version{'s' if n != 1 else ''}"] if n else []


@registry.next_steps("premise")
def premise_steps(db: DB, project, principal) -> list[registry.Step]:
    from studio.writing.service import settings_of
    s = settings_of(db, project.id)
    base = f"/p/{project.id}"
    if s is None:
        return [registry.Step("Start the writing", f"{base}/premise")]
    it = _premise(db, project)
    latest = docs.latest(db, it.id) if it else None
    if latest is None:
        text_ = "Draw the premise out of the script" if s.entry == "script" else "Write the premise"
        return [registry.Step(text_, f"{base}/premise")]
    steps = []
    if it.approved_version_id != latest.id:
        steps.append(registry.Step(f"Review premise v{latest.n}", f"{base}/premise?v={latest.id}"))
    if chosen_idea(db, project.id) is None:
        steps.append(registry.Step("Choose a logline", f"{base}/brainstorm"))
    return steps
