# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reviewable outputs ("subjects") keyed by (kind, id), resolved through a registry keyed by kind.

This change registers `keyframe` (generation-core's keyframe versions). takes-and-edits registers `take`
with `register("take", ...)` when its tables land, and a later change may register `render`. Review
tables reference subjects as (subject_kind, subject_id) without a foreign key, so adding a kind needs
no migration here.

A kind's registration gives:
- `load(db, id)`: the Subject, or None when no such output exists in the company set on the session.
- `can_see(db, auth, subject)`: whether the person may see it beyond project access (clients: shares).
- `list_project(db, project_id)`: the project's finished outputs of this kind (the review queue).
- `made_from(db, kind, id)`: outputs of this kind made from another subject (needs-a-look marks), e.g.
  takes whose source keyframe version is `id`.
- `previous(db, subject)`: the version this one was made from, if any (comments link back to it).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, load_project, not_found

KINDS = ("keyframe", "take", "render")  # the migration's check; a kind must also be registered to resolve


@dataclasses.dataclass
class Subject:
    kind: str
    id: uuid.UUID
    project_id: uuid.UUID
    shot_id: uuid.UUID | None
    media_id: uuid.UUID | None
    label: str
    state: str = "ready"
    fps: float | None = None
    duration: float | None = None
    source_keyframe_id: uuid.UUID | None = None
    lineage: dict[str, Any] = dataclasses.field(default_factory=dict)
    model: str | None = None
    trace_id: str | None = None
    prompt_version_id: uuid.UUID | None = None
    created_at: dt.datetime | None = None
    is_video: bool = False

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.id}"


Loader = Callable[[DB, uuid.UUID], Subject | None]
CanSee = Callable[[DB, Auth, Subject], bool]
Lister = Callable[[DB, uuid.UUID], list[Subject]]
MadeFrom = Callable[[DB, str, uuid.UUID], list[Subject]]
Previous = Callable[[DB, Subject], Subject | None]


@dataclasses.dataclass(frozen=True)
class Kind:
    name: str
    load: Loader
    can_see: CanSee
    list_project: Lister | None = None
    made_from: MadeFrom | None = None
    previous: Previous | None = None


_KINDS: dict[str, Kind] = {}


def register(name: str, load: Loader, can_see: CanSee, *, list_project: Lister | None = None,
             made_from: MadeFrom | None = None, previous: Previous | None = None) -> None:
    """Register a subject kind. Registering the same kind again replaces it (tests re-import modules)."""
    if name not in KINDS:
        raise ValueError(f"unknown subject kind {name!r} (add it to the review tables' check first)")
    _KINDS[name] = Kind(name, load, can_see, list_project, made_from, previous)


def registered() -> dict[str, Kind]:
    _builtin()
    return dict(_KINDS)


def kind_of(name: str) -> Kind | None:
    _builtin()
    return _KINDS.get(name)


def parse_id(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def get(db: DB, auth: Auth, kind: str, subject_id: uuid.UUID | str) -> Subject:
    """The subject the person may see, with the transaction set to its company; 404 for an unknown kind,
    a missing output, another tenant's output or one the person may not see. When the route named a
    permission, the person's effective role on the subject's project must hold it (403 otherwise)."""
    k = kind_of(kind)
    sid = parse_id(subject_id)
    if k is None or sid is None:
        raise not_found("No such output.")
    s = k.load(db, sid)
    if s is None:
        raise not_found("No such output.")
    load_project(db, auth, s.project_id)  # 404 outside the person's projects, 403 without the permission
    if not k.can_see(db, auth, s):
        raise not_found("No such output.")
    return s


def load(db: DB, kind: str, subject_id: uuid.UUID) -> Subject | None:
    """The subject in the company set on the session, without any access check (jobs, hooks)."""
    k = kind_of(kind)
    return k.load(db, subject_id) if k is not None else None


def made_from(db: DB, kind: str, subject_id: uuid.UUID) -> list[Subject]:
    """Every registered output made from (kind, id)."""
    out: list[Subject] = []
    for k in registered().values():
        if k.made_from is not None:
            out.extend(k.made_from(db, kind, subject_id))
    return out


def previous(db: DB, s: Subject) -> Subject | None:
    k = kind_of(s.kind)
    return k.previous(db, s) if k is not None and k.previous is not None else None


def list_project(db: DB, project_id: uuid.UUID) -> list[Subject]:
    out: list[Subject] = []
    for k in registered().values():
        if k.list_project is not None:
            out.extend(k.list_project(db, project_id))
    return out


# --- keyframe ---------------------------------------------------------------------------------------


def _trace_of(row) -> str | None:
    """The run trace that made this output (learning-loop 3.2: the generation run's job trace)."""
    from sqlalchemy.orm import object_session

    from studio.learning.links import run_trace_id
    return run_trace_id(object_session(row), row.run_id)


def keyframe_lineage(k) -> dict[str, Any]:
    """What made a keyframe version, as stored on its row (the prompt, chips with their phrase text,
    references, locks, model, seed, settings and the run that traced it)."""
    return {
        "prompt_typed": k.prompt_typed, "prompt_sent": k.prompt_sent, "prompt_parts": list(k.prompt_parts or []),
        "presets": list(k.chips or []), "references": list(k.references or []),
        "lock_versions": dict(k.lock_versions or {}), "model": k.model_id, "provider": k.provider_id,
        "seed": k.seed, "settings": dict(k.settings or {}), "trace_id": _trace_of(k),
        "prompt_version_id": str(k.prompt_version_id) if k.prompt_version_id else None,
        "tier": k.tier, "relation": k.relation, "parent_id": str(k.parent_id) if k.parent_id else None,
    }


def _keyframe_subject(db: DB, k) -> Subject:
    code = None
    if k.shot_id is not None:
        from studio.preproduction.models import Shot
        shot = db.get(Shot, k.shot_id)
        code = shot.code if shot else None
    label = f"Keyframe {code + ' ' if code else ''}v{k.n}" + (" (final)" if k.tier == "final" else "")
    return Subject(kind="keyframe", id=k.id, project_id=k.project_id, shot_id=k.shot_id, media_id=k.media_id,
                   label=label, state=k.state, lineage=keyframe_lineage(k), model=k.model_id,
                   trace_id=_trace_of(k), prompt_version_id=k.prompt_version_id,
                   created_at=k.created_at)


def _load_keyframe(db: DB, subject_id: uuid.UUID) -> Subject | None:
    from studio.generation.models import Keyframe
    k = db.get(Keyframe, subject_id)
    return _keyframe_subject(db, k) if k is not None else None


def _see_keyframe(db: DB, auth: Auth, s: Subject) -> bool:
    if s.shot_id is None:
        return True  # lock-test images: project access decides
    from studio.people import shares
    from studio.preproduction.shots import SHOT
    return shares.can_see(db, auth, s.project_id, SHOT, s.shot_id)


def _previous_keyframe(db: DB, s: Subject) -> Subject | None:
    parent = s.lineage.get("parent_id")
    return _load_keyframe(db, uuid.UUID(parent)) if parent else None


def _list_keyframes(db: DB, project_id: uuid.UUID) -> list[Subject]:
    from studio.generation.models import Keyframe
    rows = db.scalars(select(Keyframe).where(Keyframe.project_id == project_id, Keyframe.shot_id.is_not(None),
                                             Keyframe.state == "ready").order_by(Keyframe.created_at)).all()
    return [_keyframe_subject(db, k) for k in rows]


_BUILTIN_DONE = False


def _builtin() -> None:
    global _BUILTIN_DONE
    if not _BUILTIN_DONE:
        _BUILTIN_DONE = True
        if "keyframe" not in _KINDS:
            register("keyframe", _load_keyframe, _see_keyframe, list_project=_list_keyframes,
                     previous=_previous_keyframe)
