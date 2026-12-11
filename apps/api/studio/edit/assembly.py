# SPDX-License-Identifier: AGPL-3.0-or-later
"""Assembly (assembly spec; design, "Assembly"): approved takes in shot order, in the request, no model.

POST /projects/{id}/timeline/assemble   timeline.edit

Fresh timeline (no video clips yet): each shot of the shot list (film order) with an approved take becomes
one clip on V1, back to back from frame 0, lasting the shot's planned length or the take's length if
shorter. An approved selects take (an A/B pair kept in parts) becomes one clip per kept range, from the
range's own take, adjacent, so the A/B cut stays where the director marked it. With a beat grid, each cut
between shots moves to the nearest downbeat within the tolerance by lengthening or shortening the clip before
it, in whole frames and only within its source; a cut that would need frames beyond the source stays and is
listed as off-beat. Music goes on A2 at 0 when A2 is empty: the beat-grid song from its grid offset, else
the chosen music clips back to back.

Existing timeline: each approved shot that has no clip on V1 is inserted before the next clip in shot order
with ripple (`editops.Insert` with `before_clip`); nothing else moves and no trim changes. Clips whose approved
take changed show as needs-a-look (`timelines.needs_look`), as for any timeline.

The result lists `missing` shots (no approved take) and `off_beat` cuts.
"""
from __future__ import annotations

import dataclasses
import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, DBDep, load_project, require
from studio.edit import doc, editops, perms, timelines
from studio.edit.routes import TimelineOut, timeline_out
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["timeline"])
Edit = Annotated[Auth, Depends(require(perms.TIMELINE_EDIT))]

DEFAULT_TOLERANCE_S = 0.25


# --- pure parts ------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Piece:
    """One clip of a shot: a range of one source, with the source's length (frames at the timeline rate)."""
    source: dict[str, Any]
    src_in: int
    src_out: int
    max_src: int | None
    slot: str | None = None

    @property
    def length(self) -> int:
        return self.src_out - self.src_in


@dataclasses.dataclass
class Shot:
    shot_id: str
    code: str
    pieces: list[Piece]

    @property
    def length(self) -> int:
        return sum(p.length for p in self.pieces)


def cap(pieces: list[Piece], planned: int) -> list[Piece]:
    """Cut the pieces to the planned length, from the end (a shorter take keeps its own length)."""
    out, left = [], max(planned, 1)
    for p in pieces:
        if left <= 0:
            break
        n = min(p.length, left)
        out.append(dataclasses.replace(p, src_out=p.src_in + n))
        left -= n
    return out


def snap_cuts(shots: list[Shot], downbeats: list[int], tolerance: int) -> tuple[list[Shot], list[dict[str, Any]]]:
    """Move each cut between shots to the nearest downbeat frame within `tolerance` frames, by changing the
    out point of the last piece before the cut. Returns new shots and the cuts that could not move (the source
    ends too soon, or the clip would vanish)."""
    shots = [dataclasses.replace(s, pieces=list(s.pieces)) for s in shots]
    off: list[dict[str, Any]] = []
    t = 0
    for i, s in enumerate(shots):
        start, end = t, t + s.length
        if i < len(shots) - 1 and downbeats:
            d = min(downbeats, key=lambda b: (abs(b - end), b))
            delta = d - end
            if delta and abs(delta) <= tolerance and d > start:
                last = s.pieces[-1]
                new_out = last.src_out + delta
                if new_out - last.src_in >= 1 and (last.max_src is None or new_out <= last.max_src):
                    s.pieces[-1] = dataclasses.replace(last, src_out=new_out)
                    end = d
                else:
                    off.append({"shot_id": s.shot_id, "code": s.code, "cut_frame": end, "downbeat_frame": d,
                                "needed_frames": delta})
        t = end
    return shots, off


def clip_ids(code: str, n: int, taken: set[str]) -> list[str]:
    """Clip ids from a shot code: `12C`, or `12C.A`, `12C.B` for a kept A/B pair; never one already used."""
    base = (re.sub(r"[^A-Za-z0-9_.:-]", "-", code) or "shot")[:56]
    ids = [base] if n == 1 else [f"{base}.{chr(ord('A') + i)}" for i in range(n)]
    out = []
    for cid in ids:
        k, c = 1, cid
        while c in taken:
            k += 1
            c = f"{cid}-{k}"
        taken.add(c)
        out.append(c)
    return out


# --- reading the project -----------------------------------------------------------------------------------

def _take_source(take_id: uuid.UUID) -> dict[str, Any]:
    return {"type": "take", "take_id": str(take_id)}


def _frames(db: DB, source: dict[str, Any], fps: tuple[int, int]) -> int | None:
    return timelines.source_frames(db, doc.parse_source(source), fps)


def shot_pieces(db: DB, take_id: uuid.UUID, fps: tuple[int, int]) -> list[Piece]:
    """The approved take as pieces: its kept ranges for a selects take, else the whole take."""
    from studio.takes.models import Take
    t = db.get(Take, take_id)
    ranges = (t.ops or {}).get("selects") if t is not None and (t.ops or {}).get("op") == "selects" else None
    if ranges:
        out = []
        for r in ranges:
            src = _take_source(uuid.UUID(str(r["take_id"])))
            n = _frames(db, src, fps)
            a, b = timelines.to_frames(float(r["in_s"]), fps), timelines.to_frames(float(r["out_s"]), fps)
            if n is not None:
                b = min(b, n)
            if b > a:
                out.append(Piece(src, a, b, n, r.get("slot")))
        if out:
            return out
    src = _take_source(take_id)
    n = _frames(db, src, fps)
    return [Piece(src, 0, n or 1, n)]


def downbeat_frames(db: DB, project_id: uuid.UUID, fps: tuple[int, int]) -> tuple[list[int], Any, float]:
    from studio.preproduction.beatgrid import service as grid
    from studio.preproduction.models import MusicTrack
    track_id, offset = grid.grid_of(db, project_id)
    track = db.get(MusicTrack, track_id) if track_id else None
    if track is None or track.state != "ready":
        return [], None, 0.0
    downs = grid.marks(track, offset)["downbeats"]
    return sorted({timelines.to_frames(d, fps) for d in downs if d > 0}), track, offset


def music_clips(db: DB, project_id: uuid.UUID, fps: tuple[int, int], length: int, track, offset: float,
                taken: set[str]) -> list[doc.Clip]:
    """Music for A2: the beat-grid song from its offset, else the chosen music clips back to back."""
    from studio.takes.models import AudioClip
    out: list[doc.Clip] = []
    if length <= 0:
        return out
    if track is not None:
        src = {"type": "asset", "asset_id": str(track.media_id)}
        start = timelines.to_frames(offset, fps)
        n = timelines.to_frames(float(track.duration_s), fps) if track.duration_s else _frames(db, src, fps)
        if n is not None and n > start:
            cid = clip_ids("music", 1, taken)[0]
            out.append(doc.Clip.model_validate({"id": cid, "source": src, "src_in": start,
                                                "src_out": start + min(length, n - start), "at": 0}))
        return out
    at = 0
    rows = db.scalars(select(AudioClip).where(AudioClip.project_id == project_id, AudioClip.kind == "music",
                                              AudioClip.chosen.is_(True), AudioClip.state == "ready",
                                              AudioClip.media_id.is_not(None))
                      .order_by(AudioClip.cue_key.nulls_last(), AudioClip.created_at))
    for c in rows:
        if at >= length:
            break
        src = {"type": "audio_clip", "clip_id": str(c.id), "asset_id": str(c.media_id)}
        n = _frames(db, src, fps)
        if not n:
            continue
        cid = clip_ids(f"music-{c.cue_key or len(out) + 1}", 1, taken)[0]
        out.append(doc.Clip.model_validate({"id": cid, "source": src, "src_in": 0,
                                            "src_out": min(n, length - at), "at": at}))
        at += min(n, length - at)
    return out


# --- assembling --------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Result:
    tl: doc.Timeline
    missing: list[dict[str, Any]]
    off_beat: list[dict[str, Any]]
    added: list[str]
    snapped: int
    music: list[str]


def assemble(db: DB, project, tl: doc.Timeline, tolerance: int | None) -> Result:
    from studio.preproduction.order import film_order
    fps = tl.fps
    approved = timelines.approved_takes(db, project.id)
    order = film_order(db, project.id)
    missing = [{"shot_id": str(s.id), "code": s.code} for s in order if s.id not in approved]
    wanted = [s for s in order if s.id in approved]
    video = tl.track("video")
    if video is None:
        raise ApiError(422, "no_video_track", "The timeline has no video track.")
    tol = timelines.to_frames(DEFAULT_TOLERANCE_S, fps) if tolerance is None else tolerance
    downs, track, offset = downbeat_frames(db, project.id, fps)
    taken = {c.id for _, c in tl.clips()}
    added: list[str] = []
    off: list[dict[str, Any]] = []
    snapped = 0
    if not video.clips:  # fresh assembly
        shots = [Shot(str(s.id), s.code, cap(shot_pieces(db, approved[s.id], fps),
                                             timelines.to_frames(float(s.seconds or 0), fps)))
                 for s in wanted]
        before = [s.length for s in shots]
        shots, off = snap_cuts(shots, downs, tol)
        snapped = sum(1 for s, b in zip(shots, before, strict=True) if s.length != b)
        at = 0
        for s in shots:
            for cid, p in zip(clip_ids(s.code, len(s.pieces), taken), s.pieces, strict=True):
                video.clips.append(doc.Clip.model_validate({"id": cid, "shot_id": s.shot_id, "source": p.source,
                                                            "src_in": p.src_in, "src_out": p.src_out, "at": at}))
                at += p.length
            added.append(s.code)
    else:  # re-assembly: insert shots that have no clip, before the next clip in shot order, with ripple
        rank = {str(s.id): i for i, s in enumerate(order)}
        present = {str(c.shot_id) for c in video.clips if c.shot_id is not None}
        ops: list[Any] = []
        for s in wanted:
            if str(s.id) in present:
                continue
            pieces = cap(shot_pieces(db, approved[s.id], fps), timelines.to_frames(float(s.seconds or 0), fps))
            later = [c for c in doc.ordered(video) if c.shot_id is not None
                     and rank.get(str(c.shot_id), -1) > rank[str(s.id)]]
            nxt = later[0].id if later else None
            end = max((c.end for c in video.clips), default=0)
            for cid, p in zip(clip_ids(s.code, len(pieces), taken), pieces, strict=True):
                spot = {"before_clip": nxt} if nxt else {"at": end}
                ops.append(editops.Insert(track=video.id, id=cid, shot_id=s.id, source=doc.parse_source(p.source),
                                          src_in=p.src_in, src_out=p.src_out, **spot))
                if not nxt:
                    end += p.length
            added.append(s.code)
            present.add(str(s.id))
        if ops:
            tl = editops.apply(tl, ops)
    music: list[str] = []
    a2 = tl.track("music")
    if a2 is not None and not a2.clips:
        clips = music_clips(db, project.id, fps, tl.length, track, offset, {c.id for _, c in tl.clips()})
        a2.clips.extend(clips)
        music = [c.id for c in clips]
    return Result(tl, missing, off, added, snapped, music)


# --- route ------------------------------------------------------------------------------------------------

class AssembleIn(BaseModel):
    base_version: int | None = Field(None, ge=0, description="409 when the timeline has moved on.")
    tolerance_frames: int | None = Field(None, ge=0, le=96,
                                         description="How far a cut may move to a downbeat; default 0.25 s.")


class MissingShot(BaseModel):
    shot_id: uuid.UUID
    code: str


class OffBeatCut(BaseModel):
    shot_id: uuid.UUID
    code: str
    cut_frame: int
    downbeat_frame: int
    needed_frames: int


class AssembleOut(BaseModel):
    timeline: TimelineOut
    changed: bool
    added: list[str]
    missing: list[MissingShot]
    off_beat: list[OffBeatCut]
    snapped: int
    music: list[str]


@router.post("/projects/{project_id}/timeline/assemble", status_code=status.HTTP_201_CREATED)
@activity.logged
def assemble_route(project_id: uuid.UUID, body: AssembleIn, auth: Edit, db: DBDep) -> AssembleOut:
    project = load_project(db, auth, project_id)
    t = timelines.main_timeline(db, project, auth.user_id)
    n, tl = timelines.current_doc(db, t, project)
    if body.base_version is not None and body.base_version != n:
        raise ApiError(409, "stale_version", f"The timeline is at version {n}; reload and assemble again.", latest=n)
    before = tl.dump()
    res = assemble(db, project, tl, body.tolerance_frames)
    changed = res.tl.dump() != before
    if changed:
        note = f"Assembly: {len(res.added)} shot(s) added" + (f", {len(res.music)} music clip(s)" if res.music else "")
        v = timelines.save(db, auth, t, project, n, res.tl, via="assembly", note=note)
        activity.record(db, auth, project.id, "assembled", perms.TIMELINE, t.id,
                        f"{auth.user.name} assembled the timeline → v{v.version}"
                        + (f" ({', '.join(res.added)})" if res.added else ""),
                        {"version": v.version, "added": res.added, "missing": [m["code"] for m in res.missing],
                         "off_beat": [o["code"] for o in res.off_beat]})
    return AssembleOut(timeline=timeline_out(db, project, t), changed=changed, added=res.added,
                       missing=[MissingShot(**m) for m in res.missing],
                       off_beat=[OffBeatCut(**o) for o in res.off_beat], snapped=res.snapped, music=res.music)
