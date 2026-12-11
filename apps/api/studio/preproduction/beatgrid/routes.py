# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music grid routes: add a track (analysis job), read a track, choose the project's grid, snap and
undo a snap."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.people import shares
from studio.preproduction.beatgrid import service
from studio.preproduction.models import MusicTrack
from studio.preproduction.registrations import MUSIC_TRACK
from studio.projects import activity
from studio.schemas import JobOut

router = APIRouter(tags=["beat grid"])

View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("content.edit"))]
ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]


class TrackIn(BaseModel):
    media_id: uuid.UUID
    title: str = Field(default="", max_length=200)
    time_signature: Literal["4/4", "3/4"] = "4/4"


class TrackOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    media_id: uuid.UUID
    title: str
    state: str
    job_id: uuid.UUID | None
    tempo_bpm: float | None
    time_signature: str | None
    beats: list[float]
    downbeats: list[float]
    bar_count: int | None
    duration_s: float | None
    vocal_regions: list[dict]
    vocal_method: str | None
    error: str | None


class TrackStarted(BaseModel):
    track: TrackOut
    job: JobOut


class GridIn(BaseModel):
    track_id: uuid.UUID | None
    offset_s: float = Field(default=0, ge=0, le=3600)


class GridOut(BaseModel):
    track_id: uuid.UUID | None
    offset_s: float
    tempo_bpm: float | None = None
    beats: list[float] = []
    downbeats: list[float] = []


class SnapIn(BaseModel):
    to: Literal["bars", "beats"] = "bars"


class ShotChange(BaseModel):
    shot_id: uuid.UUID
    before: float
    after: float


class SnapOut(BaseModel):
    batch_id: uuid.UUID | None
    changes: list[ShotChange]


def track_out(t: MusicTrack) -> TrackOut:
    f = lambda v: float(v) if v is not None else None  # noqa: E731
    return TrackOut(id=t.id, project_id=t.project_id, media_id=t.media_id, title=t.title, state=t.state,
                    job_id=t.job_id, tempo_bpm=f(t.tempo_bpm), time_signature=t.time_signature,
                    beats=list(t.beats or []), downbeats=list(t.downbeats or []), bar_count=t.bar_count,
                    duration_s=f(t.duration_s), vocal_regions=list(t.vocal_regions or []),
                    vocal_method=t.vocal_method, error=t.error)


def _grid_out(db: DB, project) -> GridOut:
    track_id, offset = service.grid_of(db, project.id)
    if track_id is None:
        return GridOut(track_id=None, offset_s=0)
    track = db.get(MusicTrack, track_id)
    m = service.marks(track, offset)
    return GridOut(track_id=track_id, offset_s=offset, tempo_bpm=float(track.tempo_bpm or 0) or None, **m)


@router.post("/projects/{project_id}/music-tracks", status_code=status.HTTP_201_CREATED)
@activity.logged
def add_track(project_id: uuid.UUID, body: TrackIn, auth: Edit, db: DBDep) -> TrackStarted:
    """Analyse an uploaded audio file (tempo, bars, downbeats, vocal regions) in the background."""
    project = load_project(db, auth, project_id)
    track, job = service.start_analysis(db, project, auth.user.id, body.media_id,
                                        int(body.time_signature[0]), body.title.strip())
    activity.record(db, auth, project.id, "added", MUSIC_TRACK, track.id,
                    f"{auth.user.name} added the music track {track.title}")
    return TrackStarted(track=track_out(track), job=JobOut.model_validate(job))


@router.get("/music-tracks/{track_id}")
def get_track(track_id: uuid.UUID, auth: ItemView, db: DBDep) -> TrackOut:
    track = db.get(MusicTrack, track_id)
    if track is None:
        raise not_found("No such music track.")
    project = load_project(db, auth, track.project_id)
    if not shares.can_see(db, auth, project.id, MUSIC_TRACK, track.id):
        raise not_found("No such music track.")
    return track_out(track)


@router.get("/projects/{project_id}/beat-grid")
def get_grid(project_id: uuid.UUID, auth: View, db: DBDep) -> GridOut:
    """The project's grid with beat and bar marks in film time (the offset already applied)."""
    return _grid_out(db, load_project(db, auth, project_id))


@router.put("/projects/{project_id}/beat-grid")
@activity.logged
def put_grid(project_id: uuid.UUID, body: GridIn, auth: Edit, db: DBDep) -> GridOut:
    project = load_project(db, auth, project_id)
    track = service.set_grid(db, project, body.track_id, body.offset_s)
    what = f"{track.title} from {body.offset_s:g} s" if track else "no track"
    activity.record(db, auth, project.id, "set", MUSIC_TRACK, track.id if track else None,
                    f"{auth.user.name} set the beat grid to {what}", {"offset_s": body.offset_s})
    return _grid_out(db, project)


@router.post("/projects/{project_id}/beat-grid/snap")
@activity.logged
def snap(project_id: uuid.UUID, body: SnapIn, auth: Edit, db: DBDep) -> SnapOut:
    """Move every cut to the nearest downbeat ("bars") or beat ("beats"); keep-length shots stay."""
    project = load_project(db, auth, project_id)
    batch, changes = service.snap(db, project, auth.user.id, body.to)
    activity.record(db, auth, project.id, "snapped", "project", project.id,
                    f"{auth.user.name} snapped {len(changes)} shot{'s' if len(changes) != 1 else ''} to {body.to}",
                    {"batch_id": str(batch) if batch else None, "to": body.to})
    return SnapOut(batch_id=batch, changes=[ShotChange(shot_id=c.id, before=c.before, after=c.after)
                                            for c in changes])


@router.post("/projects/{project_id}/beat-grid/snap/undo")
@activity.logged
def undo_snap(project_id: uuid.UUID, auth: Edit, db: DBDep) -> SnapOut:
    """Put back the shot lengths of the last snap."""
    project = load_project(db, auth, project_id)
    batch, changes = service.undo_snap(db, project, auth.user.id)
    activity.record(db, auth, project.id, "undid", "project", project.id,
                    f"{auth.user.name} undid the last snap ({len(changes)} shots)", {"batch_id": str(batch)})
    return SnapOut(batch_id=batch, changes=[ShotChange(shot_id=c.id, before=c.before, after=c.after)
                                            for c in changes])
