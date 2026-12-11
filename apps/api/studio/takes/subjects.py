# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes as review subjects (review-and-approval's `review.subjects` registry, kind `take`).

Gives review a take's project, shot, clip, length, source keyframe and lineage; the takes made from a
keyframe (needs-a-look marks when that keyframe is rejected); and the take a take was derived from.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.takes.models import Take



def _trace_of(row) -> str | None:
    """The run trace that made this output (learning-loop 3.2: the generation run's job trace)."""
    from sqlalchemy.orm import object_session

    from studio.learning.links import run_trace_id
    return run_trace_id(object_session(row), row.run_id)


def lineage(t: Take) -> dict[str, Any]:
    return {
        "keyframe_id": str(t.keyframe_id) if t.keyframe_id else None, "relation": t.relation, "slot": t.slot,
        "pair_id": str(t.pair_id) if t.pair_id else None,
        "parent_take_id": str(t.parent_take_id) if t.parent_take_id else None,
        "prompt_typed": t.motion_prompt_typed, "prompt_sent": t.motion_prompt_sent,
        "prompt_parts": list(t.prompt_parts or []), "presets": list(t.chips or []),
        "references": list(t.references or []), "model": t.model_id, "provider": t.provider_id, "seed": t.seed,
        "settings": dict(t.settings or {}), "ops": dict(t.ops or {}), "tier": t.tier,
        "quote_id": str(t.quote_id) if t.quote_id else None, "trace_id": _trace_of(t),
        "prompt_version_id": str(t.prompt_version_id) if t.prompt_version_id else None,
    }


def subject(db: DB, t: Take):
    from studio.preproduction.models import Shot
    from studio.review.subjects import Subject
    from studio.takes.video import take_label
    shot = db.get(Shot, t.shot_id)
    label = f"{shot.code} · {take_label(t)}" if shot and shot.code else take_label(t)  # "1A · Take 1A"
    return Subject(kind="take", id=t.id, project_id=t.project_id, shot_id=t.shot_id, media_id=t.media_id,
                   label=label, state=t.state, fps=float(t.fps) if t.fps is not None else None,
                   duration=float(t.duration_s) if t.duration_s is not None else None,
                   source_keyframe_id=t.keyframe_id, lineage=lineage(t), model=t.model_id,
                   trace_id=_trace_of(t), prompt_version_id=t.prompt_version_id,
                   created_at=t.created_at, is_video=True)


def _load(db: DB, i: uuid.UUID):
    t = db.get(Take, i)
    return subject(db, t) if t is not None else None


def _can_see(db: DB, auth, s) -> bool:
    from studio.people import shares
    from studio.preproduction.shots import SHOT
    return shares.can_see(db, auth, s.project_id, SHOT, s.shot_id)


def _list(db: DB, project_id: uuid.UUID):
    rows = db.scalars(select(Take).where(Take.project_id == project_id, Take.state == "ready")
                      .order_by(Take.created_at))
    return [subject(db, t) for t in rows]


def _made_from(db: DB, kind: str, i: uuid.UUID):
    if kind == "keyframe":
        rows = db.scalars(select(Take).where(Take.keyframe_id == i).order_by(Take.created_at))
    elif kind == "take":
        rows = db.scalars(select(Take).where(Take.parent_take_id == i).order_by(Take.created_at))
    else:
        return []
    return [subject(db, t) for t in rows]


def _previous(db: DB, s):
    parent = s.lineage.get("parent_take_id")
    return _load(db, uuid.UUID(parent)) if parent else None


def register() -> None:
    try:
        from studio.review import subjects
    except ImportError:
        return
    subjects.register("take", _load, _can_see, list_project=_list, made_from=_made_from, previous=_previous)
