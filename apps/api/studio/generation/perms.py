# SPDX-License-Identifier: AGPL-3.0-or-later
"""What this change adds to people-and-roles (design: "Endpoints", "Permissions"): four permissions and
the share/activity item types `keyframe` and `quote`. Existing `generation.run` (quote), `projects.edit`
and `content.edit` are reused, not re-registered."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.people.permissions import PERMISSIONS, Role, register
from studio.projects import activity

_O, _P, _D = Role.owner, Role.producer, Role.director

_PERMS = (
    ("generation.spend", (_O, _P, _D), "Say yes to a paid quote (or one with licence warnings)."),
    ("models.manage", (_O, _P), "Choose the workspace's models and edit licence facts."),
    ("providers.manage", (_O,), "Save, test and remove provider keys and ComfyUI templates."),
    ("jobs.manage", (_O, _P), "Retry or cancel anyone's jobs in a project."),
)
for _name, _roles, _desc in _PERMS:
    if _name not in PERMISSIONS:  # tests re-import modules; the table is process-wide
        register(_name, _roles, _desc)
GENERATION_SPEND, MODELS_MANAGE, PROVIDERS_MANAGE, JOBS_MANAGE = (p[0] for p in _PERMS)
GENERATION_RUN = "generation.run"  # registered by people-and-roles: artists and up may ask for a quote

KEYFRAME = "keyframe"
QUOTE = "quote"


def _uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _keyframe_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    from studio.generation.models import Keyframe
    return db.scalar(select(Keyframe.id).where(Keyframe.id == item_id, Keyframe.project_id == project_id)) is not None


def _quote_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    from studio.generation.models import Quote
    return db.scalar(select(Quote.id).where(Quote.id == item_id, Quote.project_id == project_id)) is not None


def _keyframe_links(db: DB, project, ids):
    from studio.generation.models import Keyframe
    rows = db.scalars(select(Keyframe).where(Keyframe.project_id == project.id, Keyframe.id.in_(_uuids(ids))))
    out = {}
    for k in rows:
        where = f"/p/{project.id}/shots/{k.shot_id}?keyframe={k.id}" if k.shot_id else f"/p/{project.id}/jobs"
        out[str(k.id)] = (f"Keyframe {k.n} ({k.tier})", where, False)
    return out


def _quote_links(db: DB, project, ids):
    from studio.generation.models import Quote
    rows = db.scalars(select(Quote).where(Quote.project_id == project.id, Quote.id.in_(_uuids(ids))))
    return {str(q.id): (f"Quote ${q.total_usd:.2f}", f"/p/{project.id}/jobs?quote={q.id}", False) for q in rows}


for _name, _exists, _links in ((KEYFRAME, _keyframe_exists, _keyframe_links), (QUOTE, _quote_exists, _quote_links)):
    if _name not in ITEM_TYPES:
        register_item_type(_name, _exists)
    try:
        activity.register_link(_name, _links)
    except ValueError:
        pass  # already registered by an earlier import
