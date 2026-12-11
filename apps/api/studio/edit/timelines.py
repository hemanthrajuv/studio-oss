# SPDX-License-Identifier: AGPL-3.0-or-later
"""Timelines and their append-only versions, source lengths, and needs-a-look (timeline spec).

A project has one timeline, "Main cut", made on first read. Version 0 is the empty document and is never
stored. `save()` locks the timeline row, refuses a base version that is not the latest (409 naming the
latest), checks the document against its sources' lengths, and appends version latest + 1.

Needs a look is computed on read, never stored: a take clip needs a look when its shot's approved take is
another take; an audio-clip clip when another clip of the same line or cue is now the chosen one. The
approved take of a shot is the take whose current verdict is "approved" with the newest approval
(review-and-approval keeps one current verdict per take version). Nothing is swapped: the timeline only
offers the new source, and choosing it is a `swap_source` edit (a new version).
"""
from __future__ import annotations

import functools
import json
import subprocess
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset, Project
from studio.edit import doc
from studio.edit.models import MediaProxy, Timeline, TimelineVersion
from studio.projects.errors import ApiError

MAIN = "Main cut"
VIAS = ("editor", "copilot", "mcp", "assembly", "restore", "upscale")


def project_fps(project: Project) -> tuple[int, int]:
    fps = (project.settings or {}).get("fps") or 24
    if isinstance(fps, list | tuple) and len(fps) == 2:
        return int(fps[0]), int(fps[1])
    f = float(fps)
    if abs(f - round(f)) < 1e-6:
        return int(round(f)), 1
    return int(round(f * 1001 / 1000)) * 1000, 1001  # 23.976 -> 24000/1001


def main_timeline(db: DB, project: Project, by: uuid.UUID | None = None) -> Timeline:
    t = db.scalar(select(Timeline).where(Timeline.project_id == project.id).order_by(Timeline.created_at).limit(1))
    if t is None:
        t = Timeline(company_id=project.company_id, project_id=project.id, name=MAIN, created_by=by)
        db.add(t)
        db.flush()
    return t


def latest(db: DB, timeline_id: uuid.UUID) -> TimelineVersion | None:
    return db.scalar(select(TimelineVersion).where(TimelineVersion.timeline_id == timeline_id)
                     .order_by(TimelineVersion.version.desc()).limit(1))


def version_row(db: DB, timeline_id: uuid.UUID, n: int) -> TimelineVersion | None:
    return db.scalar(select(TimelineVersion).where(TimelineVersion.timeline_id == timeline_id,
                                                   TimelineVersion.version == n))


def current_doc(db: DB, t: Timeline, project: Project) -> tuple[int, doc.Timeline]:
    v = latest(db, t.id)
    if v is None:
        fps = project_fps(project)
        return 0, doc.empty(fps)
    return v.version, doc.parse(v.doc)


def versions(db: DB, timeline_id: uuid.UUID) -> list[TimelineVersion]:
    return list(db.scalars(select(TimelineVersion).where(TimelineVersion.timeline_id == timeline_id)
                           .order_by(TimelineVersion.version.desc())))


# --- source lengths -------------------------------------------------------------------------------------

def probe_file_seconds(path) -> float | None:
    """A media file's duration in seconds (ffprobe), or None."""
    from studio.edit.ffmpeg import INPUT_GUARD
    from studio.takes import ops
    try:
        out = subprocess.run([ops.ffprobe_bin(), "-v", "error", *INPUT_GUARD, "-show_entries", "format=duration",
                              "-of", "json", str(path)], capture_output=True, timeout=30, check=True).stdout
        return float(json.loads(out)["format"]["duration"])
    except (subprocess.SubprocessError, OSError, KeyError, ValueError, TypeError):
        return None


@functools.lru_cache(maxsize=512)
def _probe_seconds(key: str) -> float | None:
    from studio.media.store import get_store
    p = get_store().local_path(key)
    return probe_file_seconds(p) if p is not None and p.is_file() else None


def to_frames(seconds: float, fps: tuple[int, int]) -> int:
    return int(round(seconds * fps[0] / fps[1] + 1e-9))


def source_frames(db: DB, source: Any, fps: tuple[int, int]) -> int | None:
    """The source's length in frames at the timeline's rate, or None when it cannot be told."""
    from studio.takes.models import AudioClip, Take
    if source.type == "take":
        t = db.get(Take, source.take_id)
        if t is None:
            return None
        proxy = db.scalar(select(MediaProxy).where(MediaProxy.asset_id == t.media_id, MediaProxy.kind == "proxy540"))
        if proxy is not None and proxy.duration_frames is not None and proxy.fps is not None \
                and abs(float(proxy.fps) - fps[0] / fps[1]) < 1e-3:
            return proxy.duration_frames
        return to_frames(float(t.duration_s), fps) if t.duration_s is not None else None
    if source.type == "audio_clip":
        c = db.get(AudioClip, source.clip_id)
        return to_frames(float(c.duration_s), fps) if c is not None and c.duration_s is not None else None
    a = db.get(Asset, source.asset_id)
    if a is None:
        return None
    s = _probe_seconds(a.key)
    return to_frames(s, fps) if s is not None else None


def lengths(db: DB, tl: doc.Timeline) -> dict[str, int]:
    out: dict[str, int] = {}
    for _, c in tl.clips():
        k = doc.source_key(c.source)
        if k not in out:
            n = source_frames(db, c.source, tl.fps)
            if n is not None:
                out[k] = n
    return out


def _source_ok(db: DB, project: Project, s: Any) -> tuple[bool, bool]:
    """(belongs to the project, finished). An audio clip's asset is always the clip's own media: whatever
    `asset_id` the document carried is overwritten, so a clip cannot point at another project's file."""
    from studio.takes.models import AudioClip, Take
    if s.type == "take":
        row = db.get(Take, s.take_id)
        ok = row is not None and row.project_id == project.id
        return ok, ok and row.state == "ready" and row.media_id is not None
    if s.type == "audio_clip":
        row = db.get(AudioClip, s.clip_id)
        ok = row is not None and row.project_id == project.id
        s.asset_id = row.media_id if ok else None
        return ok, ok and row.state == "ready" and row.media_id is not None
    row = db.get(Asset, s.asset_id)
    ok = row is not None and row.project_id == project.id
    return ok, ok


def check_sources(db: DB, project: Project, tl: doc.Timeline) -> None:
    """Every source, alternate and LUT belongs to the project, and sources are finished (422 naming the
    clip)."""
    for _, c in tl.clips():
        ok, ready = _source_ok(db, project, c.source)
        if not ok:
            raise ApiError(422, "unknown_source", f"Clip {c.id}'s source is not in this project.", clip=c.id)
        if not ready:
            raise ApiError(422, "source_not_ready", f"Clip {c.id}'s source is not finished.", clip=c.id)
        for alt in c.alternates:
            if not _source_ok(db, project, alt)[0]:
                raise ApiError(422, "unknown_source", f"An alternate of clip {c.id} is not in this project.",
                               clip=c.id)
        if c.grade is not None and c.grade.lut_asset_id is not None:
            lut = db.get(Asset, c.grade.lut_asset_id)
            if lut is None or lut.project_id != project.id:
                raise ApiError(422, "unknown_lut", f"Clip {c.id}'s LUT is not a file of this project.", clip=c.id)


def fill_source_details(db: DB, tl: doc.Timeline) -> doc.Timeline:
    """Take versions (their number), filled in from the database. (Audio clips' assets are pinned by
    `check_sources`.)"""
    from studio.takes.models import Take
    for _, c in tl.clips():
        if c.source.type == "take":
            t = db.get(Take, c.source.take_id)
            if t is not None:
                c.source.version = t.n
    return tl


# --- saving ---------------------------------------------------------------------------------------------

def invalid(e: doc.Invalid) -> ApiError:
    extra = {"clip": e.clip} if e.clip else {}
    return ApiError(422, e.code, e.message, **extra)


def save(db: DB, auth: Any, t: Timeline, project: Project, base_version: int, tl: doc.Timeline, *, via: str,
         note: str = "") -> TimelineVersion:
    db.execute(select(Timeline.id).where(Timeline.id == t.id).with_for_update())
    head = db.scalar(select(func.max(TimelineVersion.version)).where(TimelineVersion.timeline_id == t.id)) or 0
    if base_version != head:
        raise ApiError(409, "stale_version", f"The timeline is at version {head}; your change was made on version "
                                             f"{base_version}. Reload and try again.", latest=head)
    if via not in VIAS:
        raise ApiError(422, "bad_via", f"via is one of {', '.join(VIAS)}.")
    check_sources(db, project, tl)
    fill_source_details(db, tl)
    try:
        doc.check(tl, lengths(db, tl))
    except doc.Invalid as e:
        raise invalid(e) from None
    v = TimelineVersion(company_id=t.company_id, timeline_id=t.id, version=head + 1, doc=tl.dump(),
                        based_on=base_version or None, via=via, note=(note or "").strip()[:500],
                        created_by=auth.user_id if auth is not None else None)
    db.add(v)
    db.flush()
    from studio.edit import render
    render.want_proxies_for(db, project, tl, v.created_by)
    return v


def restore(db: DB, auth: Any, t: Timeline, project: Project, n: int, base_version: int | None = None) -> TimelineVersion:
    old = version_row(db, t.id, n)
    if old is None:
        raise ApiError(404, "no_version", f"There is no version {n}.")
    head = latest(db, t.id)
    base = head.version if base_version is None and head is not None else (base_version or 0)
    return save(db, auth, t, project, base, doc.parse(old.doc), via="restore", note=f"Restored version {n}")


# --- needs a look ---------------------------------------------------------------------------------------

def approved_takes(db: DB, project_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
    """Shot id -> the take approved most recently (current verdict 'approved')."""
    from studio.review.models import Verdict
    from studio.takes.models import Take
    rows = db.execute(select(Verdict.subject_id, Verdict.verdict, Verdict.created_at, Take.shot_id)
                      .join(Take, Take.id == Verdict.subject_id)
                      .where(Verdict.project_id == project_id, Verdict.subject_kind == "take")
                      .order_by(Verdict.created_at.desc(), Verdict.id.desc())).all()
    current: dict[uuid.UUID, tuple[str, Any, uuid.UUID]] = {}
    for take_id, verdict, at, shot_id in rows:
        current.setdefault(take_id, (verdict, at, shot_id))
    best: dict[uuid.UUID, tuple[Any, uuid.UUID]] = {}
    for take_id, (verdict, at, shot_id) in current.items():
        if verdict == "approved" and (shot_id not in best or at > best[shot_id][0]):
            best[shot_id] = (at, take_id)
    return {s: tid for s, (_, tid) in best.items()}


def _approved_lineage(db: DB, take_id: uuid.UUID) -> set[uuid.UUID]:
    """The take and the takes it was cut from (a selects take approves its sources' ranges too)."""
    from studio.takes.models import Take
    t = db.get(Take, take_id)
    out = {take_id}
    if t is not None:
        for r in (t.ops or {}).get("selects") or []:
            try:
                out.add(uuid.UUID(str(r.get("take_id"))))
            except (ValueError, TypeError):
                pass
    return out


def needs_look(db: DB, project_id: uuid.UUID, tl: doc.Timeline) -> dict[str, dict[str, Any]]:
    """Clip id -> {reason, suggest (the source to swap to)} for clips whose source changed."""
    from studio.takes.models import AudioClip, Take
    approved = approved_takes(db, project_id)
    out: dict[str, dict[str, Any]] = {}
    for _, c in tl.clips():
        s = c.source
        if s.type == "take":
            t = db.get(Take, s.take_id)
            shot_id = c.shot_id or (t.shot_id if t else None)
            now = approved.get(shot_id) if shot_id else None
            if now is not None and s.take_id not in _approved_lineage(db, now):
                nt = db.get(Take, now)
                out[c.id] = {"reason": "reapproved", "message": "Another take of this shot was approved.",
                             "suggest": {"type": "take", "take_id": str(now), "version": nt.n if nt else None}}
        elif s.type == "audio_clip":
            a = db.get(AudioClip, s.clip_id)
            if a is None or a.chosen:
                continue
            same = (AudioClip.line_id == a.line_id) if a.line_id else (AudioClip.cue_key == a.cue_key)
            newer = db.scalar(select(AudioClip).where(AudioClip.project_id == project_id, AudioClip.kind == a.kind,
                                                      same, AudioClip.chosen.is_(True), AudioClip.id != a.id).limit(1))
            if newer is not None and (a.line_id or a.cue_key):
                out[c.id] = {"reason": "newer_audio", "message": "A newer version of this audio is chosen.",
                             "suggest": {"type": "audio_clip", "clip_id": str(newer.id),
                                         "asset_id": str(newer.media_id) if newer.media_id else None}}
    return out
