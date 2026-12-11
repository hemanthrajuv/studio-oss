# SPDX-License-Identifier: AGPL-3.0-or-later
"""What edit-and-delivery adds to people-and-roles' permission table (design: "Endpoints and permissions").

Reused, not registered here: `projects.view` (read timelines, renders, presets and deliveries) and
`generation.run` (upscale spends).
"""
from __future__ import annotations

from studio.people.permissions import PERMISSIONS, Role, register

_O, _P, _D, _E = Role.owner, Role.producer, Role.director, Role.editor

_PERMS = (
    ("timeline.edit", (_O, _P, _D, _E), "Edit, assemble, restore and render the project's timeline."),
    ("delivery.manage", (_O, _P, _E), "Deliver a cut: render presets, tick the checklist, captions, OTIO and "
                                      "sending to client review."),
    ("delivery.presets", (_O, _P), "Add and change the company's delivery presets."),
)
for _name, _roles, _desc in _PERMS:
    if _name not in PERMISSIONS:  # tests re-import modules; the table is process-wide
        register(_name, _roles, _desc)

TIMELINE_EDIT, DELIVERY_MANAGE, DELIVERY_PRESETS = (p[0] for p in _PERMS)
PROJECTS_VIEW = "projects.view"
GENERATION_RUN = "generation.run"

# --- item types for the activity log and shares ---------------------------------------------------------
import uuid  # noqa: E402

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session as DB  # noqa: E402

from studio.people.item_types import ITEM_TYPES, register_item_type  # noqa: E402
from studio.projects import activity  # noqa: E402

TIMELINE, RENDER, DELIVERY = "timeline", "render", "delivery"


def _uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _exists(model_name: str):
    def check(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        from studio.edit import models
        m = getattr(models, model_name)
        return db.scalar(select(m.id).where(m.id == item_id, m.project_id == project_id)) is not None
    return check


def _links(model_name: str, label, url):
    def links(db: DB, project, ids):
        from studio.edit import models
        m = getattr(models, model_name)
        rows = db.scalars(select(m).where(m.project_id == project.id, m.id.in_(_uuids(ids))))
        return {str(r.id): (label(r), url(project, r), False) for r in rows}
    return links


_TYPES = (
    (TIMELINE, "Timeline", lambda r: r.name, lambda p, r: f"/p/{p.id}/edit"),
    (RENDER, "Render", lambda r: f"{r.purpose.capitalize()} render of v{r.version}",
     lambda p, r: f"/p/{p.id}/edit?render={r.id}"),
    (DELIVERY, "Delivery", lambda r: f"Delivery of v{r.version}", lambda p, r: f"/p/{p.id}/delivery?d={r.id}"),
)
for _name, _model, _label, _url in _TYPES:
    if _name not in ITEM_TYPES:
        register_item_type(_name, _exists(_model))
    try:
        activity.register_link(_name, _links(_model, _label, _url))
    except ValueError:
        pass  # already registered by an earlier import
