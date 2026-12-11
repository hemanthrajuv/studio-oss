# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music tracks, the project's beat grid and snapping, as the routes and the job use them.

The grid is two columns on `projects` (`beat_grid_track_id`, `beat_offset_s`), read and written with
SQL here because the foundations ORM mapping of `projects` does not carry them.
"""
from __future__ import annotations

import os
import pathlib
import tempfile
import uuid
from decimal import Decimal

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset
from studio.jobs import queue
from studio.preproduction.beatgrid import snap as snapping
from studio.preproduction.models import MusicTrack, Shot, ShotRevision
from studio.preproduction.order import film_order
from studio.projects.errors import ApiError

KIND = "beatgrid.analyze"
AUDIO_TYPES = ("audio/wav", "audio/mpeg", "audio/flac")


def refuse(error: str, detail: str, code: int = 422) -> ApiError:
    return ApiError(code, error, detail)


def start_analysis(db: DB, project, user_id: uuid.UUID, media_id: uuid.UUID, beats_per_bar: int,
                   title: str = "") -> tuple[MusicTrack, object]:
    """Create the track and queue its analysis; refuses a file that is not a supported audio type
    before any job starts."""
    asset = db.scalar(select(Asset).where(Asset.id == media_id, Asset.project_id == project.id))
    if asset is None:
        raise refuse("not_found", "No such file in this project.", status.HTTP_404_NOT_FOUND)
    if asset.content_type not in AUDIO_TYPES:
        raise refuse("not_audio", "That file is not a supported audio type (WAV, MP3 or FLAC).")
    track = MusicTrack(company_id=project.company_id, project_id=project.id, media_id=asset.id,
                       title=(title or asset.filename)[:200], created_by=user_id)
    db.add(track)
    db.flush()
    job = queue.enqueue(db, project.company_id, KIND, {"track_id": str(track.id), "beats_per_bar": beats_per_bar},
                        project_id=project.id, created_by=user_id)
    track.job_id = job.id
    db.flush()
    return track, job


def local_copy(store, key: str) -> tuple[pathlib.Path, bool]:
    """A path to the object on disk: the store's own file, or a temporary copy (second value True)."""
    path = store.local_path(key)
    if path is not None and pathlib.Path(path).is_file():
        return pathlib.Path(path), False
    fd, name = tempfile.mkstemp(prefix="studio-track-")
    with os.fdopen(fd, "wb") as f:
        f.write(store.get(key))
    return pathlib.Path(name), True


# ---------------------------------------------------------------- the grid

def grid_of(db: DB, project_id: uuid.UUID) -> tuple[uuid.UUID | None, float]:
    row = db.execute(text("select beat_grid_track_id, beat_offset_s from projects where id = :p"),
                     {"p": project_id}).one()
    return row.beat_grid_track_id, float(row.beat_offset_s or 0)


def set_grid(db: DB, project, track_id: uuid.UUID | None, offset_s: float) -> MusicTrack | None:
    track = None
    if track_id is not None:
        track = db.scalar(select(MusicTrack).where(MusicTrack.id == track_id, MusicTrack.project_id == project.id))
        if track is None:
            raise refuse("not_found", "No such music track in this project.", status.HTTP_404_NOT_FOUND)
        if track.state != "ready":
            raise refuse("not_ready", "That track has not been analysed yet.", status.HTTP_409_CONFLICT)
        if track.duration_s is not None and offset_s >= float(track.duration_s):
            raise refuse("bad_offset", "The offset is past the end of the song.")
    db.execute(text("update projects set beat_grid_track_id = :t, beat_offset_s = :o where id = :p"),
               {"t": track_id, "o": offset_s if track_id else 0, "p": project.id})
    return track


def grid_track(db: DB, project) -> tuple[MusicTrack, float]:
    track_id, offset = grid_of(db, project.id)
    track = db.get(MusicTrack, track_id) if track_id else None
    if track is None or track.state != "ready":
        raise refuse("no_grid", "Choose an analysed music track as the beat grid first.", status.HTTP_409_CONFLICT)
    return track, offset


def marks(track: MusicTrack, offset: float) -> dict:
    """Beat and bar marks in film time (from `offset` seconds into the song)."""
    beats = [round(b - offset, 4) for b in track.beats or [] if b - offset >= -1e-6]
    downs = [round(d - offset, 4) for d in track.downbeats or [] if d - offset >= -1e-6]
    return {"beats": beats, "downbeats": downs}


# ---------------------------------------------------------------- snapping

def _seconds(v) -> float:
    return float(v) if isinstance(v, Decimal | int | float) else float(v or 0)


def snap(db: DB, project, user_id: uuid.UUID, to: str) -> tuple[uuid.UUID | None, list[snapping.Change]]:
    """Snap every unlocked shot's cut to the grid; one `snap` revision per changed shot, all with one
    batch id. Returns (batch id or None when nothing moved, changes)."""
    track, offset = grid_track(db, project)
    shots = film_order(db, project.id, for_update=True)
    if not shots:
        raise refuse("no_shots", "There are no shots to snap yet.", status.HTTP_409_CONFLICT)
    changes = snapping.snap([snapping.ShotLength(s.id, _seconds(s.seconds), s.keep_length) for s in shots],
                            track.beats or [], track.downbeats or [], offset, to)
    if not changes:
        return None, []
    batch = uuid.uuid4()
    by_id = {s.id: s for s in shots}
    for c in changes:
        shot = by_id[c.id]
        shot.seconds = Decimal(str(c.after))
        db.add(ShotRevision(company_id=project.company_id, shot_id=shot.id, by=user_id, reason="snap",
                            before={"seconds": c.before}, after={"seconds": c.after, "to": to},
                            snap_batch_id=batch))
    db.execute(text("update shots set updated_at = clock_timestamp() where id = any(:ids)"),
               {"ids": [c.id for c in changes]})
    db.flush()
    return batch, changes


def last_snap_batch(db: DB, project_id: uuid.UUID) -> uuid.UUID | None:
    """The newest snap batch of the project that has not been undone."""
    return db.execute(text("""
        select r.snap_batch_id from shot_revisions r join shots s on s.id = r.shot_id
        where s.project_id = :p and r.reason = 'snap'
          and not exists (select 1 from shot_revisions u
                          where u.snap_batch_id = r.snap_batch_id and u.reason = 'undo_snap')
        order by r.at desc limit 1"""), {"p": project_id}).scalar()


def undo_snap(db: DB, project, user_id: uuid.UUID) -> tuple[uuid.UUID, list[snapping.Change]]:
    batch = last_snap_batch(db, project.id)
    if batch is None:
        raise refuse("nothing_to_undo", "There is no snap to undo.", status.HTTP_409_CONFLICT)
    revs = db.scalars(select(ShotRevision).where(ShotRevision.snap_batch_id == batch,
                                                 ShotRevision.reason == "snap")).all()
    out = []
    for r in revs:
        shot = db.get(Shot, r.shot_id, with_for_update=True)
        before = float(r.before["seconds"])
        now = _seconds(shot.seconds)
        shot.seconds = Decimal(str(before))
        db.add(ShotRevision(company_id=project.company_id, shot_id=shot.id, by=user_id, reason="undo_snap",
                            before={"seconds": now}, after={"seconds": before}, snap_batch_id=batch))
        out.append(snapping.Change(shot.id, now, before))
    db.flush()
    return batch, out
