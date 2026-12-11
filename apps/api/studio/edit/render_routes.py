# SPDX-License-Identifier: AGPL-3.0-or-later
"""Render routes (timeline spec, "Render a timeline version", "Render lineage").

POST /timelines/{id}/renders     timeline.edit   render a version (default: the latest) as preview or master
GET  /timelines/{id}/renders     projects.view   the timeline's renders, newest first
GET  /renders/{id}               projects.view   one render: version, settings, measurements, each clip's
                                                 source (lineage), the ffmpeg command and a download link
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.edit import guests, perms, render, timelines
from studio.edit.models import Render
from studio.edit.routes import load_timeline
from studio.media import signing
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["timeline"])

ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(perms.TIMELINE_EDIT, project_param=None, project_from_item=True))]


class RenderIn(BaseModel):
    version: int | None = Field(None, ge=1, description="Timeline version; the latest when left out.")
    purpose: Literal["preview", "master"] = "preview"
    preset_key: str | None = Field(None, max_length=60, description="A delivery preset for a master's settings.")


class RenderMedia(BaseModel):
    asset_id: uuid.UUID
    url: str
    expires_at: dt.datetime


class RenderOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    timeline_id: uuid.UUID | None
    version: int
    purpose: str
    preset_key: str | None
    state: str
    job_id: uuid.UUID | None
    duration_frames: int | None
    lufs_i: float | None
    true_peak_db: float | None
    silent: bool
    error: str | None
    media: RenderMedia | None
    created_at: dt.datetime
    finished_at: dt.datetime | None


class RenderDetail(RenderOut):
    settings: dict[str, Any]
    clips: list[dict[str, Any]]
    ffmpeg_cmd: str | None


def _media(asset_id: uuid.UUID | None) -> RenderMedia | None:
    if asset_id is None:
        return None
    url, expires = signing.sign(asset_id)
    return RenderMedia(asset_id=asset_id, url=url, expires_at=dt.datetime.fromtimestamp(expires, dt.UTC))


def guest_view(out: RenderOut | RenderDetail, r: Render) -> RenderOut | RenderDetail:
    """For a guest: no job, error, ffmpeg command, model or provider; settings only the output size."""
    upd: dict[str, Any] = {"job_id": None, "error": None}
    if isinstance(out, RenderDetail):
        o = (r.settings or {}).get("output") or {}
        upd.update(settings={"output": {k: o.get(k) for k in ("width", "height", "fps")}},
                   clips=guests.render_clips_for_guest(r.clips or []), ffmpeg_cmd=None)
    return out.model_copy(update=upd)


def render_out(r: Render, detail: bool = False) -> RenderOut | RenderDetail:
    base = dict(id=r.id, project_id=r.project_id, timeline_id=r.timeline_id, version=r.version, purpose=r.purpose,
                preset_key=r.preset_key, state=r.state, job_id=r.job_id, duration_frames=r.duration_frames,
                lufs_i=float(r.lufs_i) if r.lufs_i is not None else None,
                true_peak_db=float(r.true_peak_db) if r.true_peak_db is not None else None,
                silent=bool(r.silent), error=r.error, media=_media(r.asset_id) if r.state == "ready" else None,
                created_at=r.created_at, finished_at=r.finished_at)
    if detail:
        return RenderDetail(**base, settings=r.settings or {}, clips=r.clips or [], ffmpeg_cmd=r.ffmpeg_cmd)
    return RenderOut(**base)


@router.post("/timelines/{timeline_id}/renders", status_code=status.HTTP_202_ACCEPTED)
def start_render(timeline_id: uuid.UUID, body: RenderIn, auth: ItemEdit, db: DBDep) -> RenderOut:
    t, project = load_timeline(db, auth, timeline_id)
    latest = timelines.latest(db, t.id)
    n = body.version or (latest.version if latest else 0)
    v = timelines.version_row(db, t.id, n) if n else None
    if v is None:
        raise ApiError(422, "no_version", "There is no saved version to render yet." if not n
                       else f"There is no version {n}.")
    r = render.start(db, auth, project, t, v, body.purpose, preset_key=body.preset_key)
    activity.record(db, auth, project.id, "rendered", perms.RENDER, r.id,
                    f"{auth.user.name} started a {body.purpose} render of timeline v{v.version}",
                    {"version": v.version, "purpose": body.purpose, "preset": r.preset_key})
    return render_out(r)


@router.get("/timelines/{timeline_id}/renders")
def list_renders(timeline_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[RenderOut]:
    t, project = load_timeline(db, auth, timeline_id)
    rows = db.scalars(select(Render).where(Render.timeline_id == t.id, Render.purpose != "delivery")
                      .order_by(Render.created_at.desc()).limit(200))
    if guests.is_guest(db, auth, project.id):
        return [guest_view(render_out(r), r) for r in rows
                if guests.render_visible(db, auth, project.id, r.clips or [])]
    return [render_out(r) for r in rows]


@router.get("/renders/{render_id}")
def get_render(render_id: uuid.UUID, auth: ItemView, db: DBDep) -> RenderDetail:
    r = db.get(Render, render_id)
    if r is None:
        raise not_found("No such render.")
    load_project(db, auth, r.project_id)
    if guests.is_guest(db, auth, r.project_id):
        if not guests.render_visible(db, auth, r.project_id, r.clips or []):
            raise not_found("No such render.")
        return guest_view(render_out(r, detail=True), r)
    return render_out(r, detail=True)
