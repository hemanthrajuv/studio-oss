# SPDX-License-Identifier: AGPL-3.0-or-later
"""What takes-and-edits adds to people-and-roles (design: "Endpoints"): three permissions and the item
types `take`, `audio_clip`, `voice` and `blocking_run`. Existing `projects.view` and `generation.run` are
reused, not re-registered."""
from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.people.permissions import PERMISSIONS, Role, register
from studio.projects import activity

_O, _P, _D, _A, _E = Role.owner, Role.producer, Role.director, Role.artist, Role.editor

_PERMS = (
    ("takes.edit", (_O, _P, _D, _E, _A), "Retrim, punch in, flip, set selects and grab frames of takes."),
    ("takes.choose", (_O, _P, _D), "Choose the take a shot uses."),
    ("audio.edit", (_O, _P, _D, _E), "Edit voices, voice lines and music cues, and choose audio clips."),
)
for _name, _roles, _desc in _PERMS:
    if _name not in PERMISSIONS:  # tests re-import modules; the table is process-wide
        register(_name, _roles, _desc)
TAKES_EDIT, TAKES_CHOOSE, AUDIO_EDIT = (p[0] for p in _PERMS)
GENERATION_RUN = "generation.run"
PROJECTS_VIEW = "projects.view"

TAKE, AUDIO_CLIP, VOICE, BLOCKING_RUN = "take", "audio_clip", "voice", "blocking_run"


def _uuids(ids) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(str(i)))
        except ValueError:
            pass
    return out


def _exists(model_name: str) -> Callable[[DB, uuid.UUID, uuid.UUID], bool]:
    def check(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        from studio.takes import models
        m = getattr(models, model_name)
        return db.scalar(select(m.id).where(m.id == item_id, m.project_id == project_id)) is not None
    return check


def _take_links(db: DB, project, ids):
    from studio.takes.models import Take
    rows = db.scalars(select(Take).where(Take.project_id == project.id, Take.id.in_(_uuids(ids))))
    return {str(t.id): (f"Take {t.n}{t.slot or ''} ({t.relation.replace('_', '-')})",
                        f"/p/{project.id}/shots/{t.shot_id}?take={t.id}", False) for t in rows}


def _clip_links(db: DB, project, ids):
    from studio.takes.models import AudioClip
    rows = db.scalars(select(AudioClip).where(AudioClip.project_id == project.id, AudioClip.id.in_(_uuids(ids))))
    return {str(c.id): (f"{c.kind.capitalize()} clip", f"/p/{project.id}/sound?clip={c.id}", False) for c in rows}


def _voice_links(db: DB, project, ids):
    from studio.takes.models import Voice
    rows = db.scalars(select(Voice).where(Voice.project_id == project.id, Voice.id.in_(_uuids(ids))))
    return {str(v.id): (f"Voice v{v.n}", f"/p/{project.id}/sound?voice={v.id}", False) for v in rows}


def _blocking_links(db: DB, project, ids):
    from studio.takes.models import BlockingRun
    rows = db.scalars(select(BlockingRun).where(BlockingRun.project_id == project.id,
                                                BlockingRun.id.in_(_uuids(ids))))
    return {str(r.id): (f"Blocking v{r.n}", f"/p/{project.id}/shots/{r.shot_id}?blocking={r.id}", False)
            for r in rows}


for _name, _model, _links in ((TAKE, "Take", _take_links), (AUDIO_CLIP, "AudioClip", _clip_links),
                              (VOICE, "Voice", _voice_links), (BLOCKING_RUN, "BlockingRun", _blocking_links)):
    if _name not in ITEM_TYPES:
        register_item_type(_name, _exists(_model))
    try:
        activity.register_link(_name, _links)
    except ValueError:
        pass  # already registered by an earlier import
