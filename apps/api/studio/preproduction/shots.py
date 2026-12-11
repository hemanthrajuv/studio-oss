# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shot reads: the project's shots in film order, one shot and its revision history. A client sees only
shots shared with them. Writes are in studio.preproduction.shotlist."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.people import shares
from studio.preproduction import actions
from studio.preproduction.models import Shot, ShotRevision
from studio.preproduction.order import film_order
from studio.preproduction.registrations import SHOT

router = APIRouter(tags=["shots"])

View = Annotated[Auth, Depends(require("projects.view"))]
ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]


class ShotOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    scene_element_id: uuid.UUID | None
    beat_key: str | None
    code: str
    position: int
    size: str | None
    angle: str | None
    lens_mm: float | None
    move: str | None
    light: str | None
    seconds: float
    action: str
    keyframe_prompt: str
    motion_prompt: str
    keyframe_origin: str
    transition_in: str | None
    transition_out: str | None
    screen_direction: str
    has_text: bool
    pair_type: str
    keep_length: bool
    complexity: float | None
    complexity_band: str | None
    complexity_factors: dict
    needs_look: bool
    board_frame_media_id: uuid.UUID | None
    chosen_keyframe_id: uuid.UUID | None
    chosen_take_id: uuid.UUID | None
    archived_at: dt.datetime | None
    one_action_warning: str | None = None
    status: Literal["planned", "boarded", "keyframed", "taken"] = "planned"
    slot: Literal["keyframe", "board_frame", "empty"] = "empty"


class RevisionOut(BaseModel):
    id: uuid.UUID
    at: dt.datetime
    by: uuid.UUID | None
    reason: str
    before: dict[str, Any]
    after: dict[str, Any]
    snap_batch_id: uuid.UUID | None


def shot_out(s: Shot) -> ShotOut:
    f = lambda v: float(v) if v is not None else None  # noqa: E731
    return ShotOut(id=s.id, project_id=s.project_id, scene_element_id=s.scene_element_id, beat_key=s.beat_key,
                   code=s.code, position=s.position, size=s.size, angle=s.angle, lens_mm=f(s.lens_mm),
                   move=s.move, light=s.light, seconds=float(s.seconds), action=s.action,
                   keyframe_prompt=s.keyframe_prompt, motion_prompt=s.motion_prompt,
                   keyframe_origin=s.keyframe_origin, transition_in=s.transition_in,
                   transition_out=s.transition_out, screen_direction=s.screen_direction, has_text=s.has_text,
                   pair_type=s.pair_type, keep_length=s.keep_length, complexity=f(s.complexity),
                   complexity_band=s.complexity_band, complexity_factors=s.complexity_factors or {},
                   needs_look=s.needs_look, board_frame_media_id=s.board_frame_media_id,
                   chosen_keyframe_id=s.chosen_keyframe_id, chosen_take_id=s.chosen_take_id,
                   archived_at=s.archived_at, one_action_warning=actions.warning(s.action),
                   status=("taken" if s.chosen_take_id else "keyframed" if s.chosen_keyframe_id
                           else "boarded" if s.board_frame_media_id else "planned"),
                   slot=("keyframe" if s.chosen_keyframe_id else "board_frame" if s.board_frame_media_id
                         else "empty"))


def load_shot(db, auth: Auth, shot_id: uuid.UUID) -> Shot:
    """A shot the person may see (404 otherwise, as if it did not exist)."""
    shot = db.get(Shot, shot_id)
    if shot is None:
        raise not_found("No such shot.")
    load_project(db, auth, shot.project_id)
    if not shares.can_see(db, auth, shot.project_id, SHOT, shot.id):
        raise not_found("No such shot.")
    return shot


@router.get("/projects/{project_id}/shots", openapi_extra={"x-agent-tool": {"name": "list_shots", "kind": "read", "summary": "List the shots"}})
def list_shots(project_id: uuid.UUID, auth: View, db: DBDep) -> list[ShotOut]:
    project = load_project(db, auth, project_id)
    shots = film_order(db, project.id)
    seen = shares.visible(db, auth, project.id, SHOT, [s.id for s in shots])
    return [shot_out(s) for s in shots if s.id in seen]


@router.get("/shots/{shot_id}", openapi_extra={"x-agent-tool": {"name": "get_shot", "kind": "read", "summary": "Open shot {shot_id}"}})
def get_shot(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> ShotOut:
    return shot_out(load_shot(db, auth, shot_id))


@router.get("/shots/{shot_id}/revisions")
def shot_revisions(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[RevisionOut]:
    shot = load_shot(db, auth, shot_id)
    rows = db.scalars(select(ShotRevision).where(ShotRevision.shot_id == shot.id).order_by(ShotRevision.at))
    return [RevisionOut(id=r.id, at=r.at, by=r.by, reason=r.reason, before=r.before, after=r.after,
                        snap_batch_id=r.snap_batch_id) for r in rows]
