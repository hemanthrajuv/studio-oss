# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the Edit tab plays and draws for each source of a timeline version (edit spec; design, "Proxies").

GET /timelines/{id}/media?version=n   projects.view   {sources: {<take_id | asset_id | audio clip id>: ...}}

Per source: signed URLs for the original and, when ready, the 540p proxy made at the timeline's frame rate;
the thumbnail sprite and its layout; waveform peaks; the source's length in timeline frames. Proxies are made
when a version places a source or a take is approved (`render.want_proxies_for`); until then `proxy_url`,
`thumbs` and `waveform` are null and the original plays.

Guests see the sources of the clips the guest timeline shows them (shared shots only, no alternates), the same
filter as `GET /projects/{id}/timeline`.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from studio.db.models import Asset
from studio.deps import Auth, DBDep, require
from studio.edit import doc, guests, perms, timelines
from studio.edit.models import MediaProxy
from studio.edit.routes import load_timeline
from studio.media import signing
from studio.projects.errors import ApiError

router = APIRouter(tags=["timeline"])
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]


class Thumbs(BaseModel):
    url: str
    cols: int
    rows: int
    count: int
    every_s: float
    w: int
    h: int | None


class SourceMedia(BaseModel):
    kind: Literal["take", "asset", "audio_clip"]
    media_id: uuid.UUID | None
    shot_id: uuid.UUID | None = None
    shot_code: str | None = None
    proxy_url: str | None
    original_url: str | None
    thumbs: Thumbs | None
    waveform: list[float] | None
    waveform_rate: int | None
    fps: list[int]
    duration_frames: int | None


class TimelineMediaOut(BaseModel):
    timeline_id: uuid.UUID
    version: int
    fps: list[int]
    expires_at: dt.datetime | None
    sources: dict[str, SourceMedia]


def _key(s: dict) -> str | None:
    return {"take": s.get("take_id"), "asset": s.get("asset_id"), "audio_clip": s.get("clip_id")}.get(s.get("type"))


def _media(db, s: dict) -> tuple[uuid.UUID | None, uuid.UUID | None, str | None, tuple[int, int] | None]:
    """(media asset, shot, shot code, source pixel size) of a source."""
    from studio.preproduction.models import Shot
    from studio.takes.models import AudioClip, Take
    kind, key = s.get("type"), uuid.UUID(str(_key(s)))
    if kind == "take":
        t = db.get(Take, key)
        if t is None:
            return None, None, None, None
        shot = db.get(Shot, t.shot_id)
        return t.media_id, t.shot_id, shot.code if shot else None, (t.width, t.height) if t.width else None
    if kind == "audio_clip":
        a = db.get(AudioClip, key)
        return (a.media_id if a else None), None, None, None
    return key, None, None, None


def _sources(d: dict, with_alternates: bool) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for track in d.get("tracks") or []:
        for c in track.get("clips") or []:
            for s in [c.get("source") or {}, *((c.get("alternates") or []) if with_alternates else [])]:
                k = _key(s)
                if k is not None:
                    out.setdefault(str(k), s)
    return out


@router.get("/timelines/{timeline_id}/media")
def timeline_media(timeline_id: uuid.UUID, auth: ItemView, db: DBDep,
                   version: Annotated[int | None, Query(ge=1)] = None) -> TimelineMediaOut:
    t, project = load_timeline(db, auth, timeline_id)
    if version is None:
        n, tl = timelines.current_doc(db, t, project)
    else:
        v = timelines.version_row(db, t.id, version)
        if v is None:
            raise ApiError(404, "not_found", f"There is no version {version}.")
        n, tl = v.version, doc.parse(v.doc)
    fps = tuple(tl.fps)
    d = tl.model_dump(mode="json")
    guest = guests.is_guest(db, auth, project.id)
    if guest:
        d = guests.doc_for_guest(db, auth, project.id, d)
    out: dict[str, SourceMedia] = {}
    expires = None
    for key, s in _sources(d, with_alternates=not guest).items():
        try:
            media_id, shot_id, code, size = _media(db, s)
        except ValueError:
            continue
        a = db.get(Asset, media_id) if media_id else None
        if a is not None and a.project_id != project.id:
            a = None  # never sign another project's file
        original = None
        if a is not None:
            original, exp = signing.sign(a.id)
            expires = exp if expires is None else min(expires, exp)
        proxies = {p.kind: p for p in db.scalars(select(MediaProxy).where(MediaProxy.asset_id == a.id))} if a else {}
        proxy = proxies.get("proxy540")
        proxy_url = None
        if proxy is not None and proxy.asset_ref and proxy.fps is not None \
                and abs(float(proxy.fps) - fps[0] / fps[1]) < 1e-3:
            proxy_url, _ = signing.sign(proxy.asset_ref)
        thumbs = None
        if (th := proxies.get("thumbs")) is not None and th.asset_ref:
            lay = th.data or {}
            cols, count = int(lay.get("columns") or 1), int(lay.get("count") or 1)
            h = lay.get("height") or (2 * round(160 * size[1] / size[0] / 2) if size else None)
            thumbs = Thumbs(url=signing.sign(th.asset_ref)[0], cols=cols, rows=lay.get("rows") or -(-count // cols),
                            count=count, every_s=lay.get("every_s") or 1, w=lay.get("width") or 160, h=h)
        wave = proxies.get("waveform")
        known = [p.duration_frames for p in proxies.values() if p.duration_frames is not None and p.fps is not None
                 and abs(float(p.fps) - fps[0] / fps[1]) < 1e-3]
        frames = known[0] if known else (timelines.source_frames(db, doc.parse_source(s), fps) if a else None)
        out[key] = SourceMedia(kind=s["type"], media_id=a.id if a else None, shot_id=shot_id, shot_code=code,
                               proxy_url=proxy_url, original_url=original, thumbs=thumbs,
                               waveform=(wave.data or {}).get("peaks") if wave else None,
                               waveform_rate=(wave.data or {}).get("rate") if wave else None,
                               fps=list(fps), duration_frames=frames)
    return TimelineMediaOut(timeline_id=t.id, version=n, fps=list(fps),
                            expires_at=dt.datetime.fromtimestamp(expires, dt.UTC) if expires else None, sources=out)
