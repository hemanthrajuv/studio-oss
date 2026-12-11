# SPDX-License-Identifier: AGPL-3.0-or-later
"""Timeline routes (edit-and-delivery design, "Endpoints").

GET  /projects/{id}/timeline                 projects.view   the main timeline at its latest version
GET  /timelines/{id}/versions                projects.view   every version, newest first (no documents)
GET  /timelines/{id}/versions/{n}            projects.view   one version's document
POST /timelines/{id}/edits                   timeline.edit   ops applied to base_version -> a new version
POST /timelines/{id}/restore                 timeline.edit   an earlier version saved as the newest

Assembly, renders and upscale routes live in their own modules and are wired by `studio.edit.setup`.
A stale base version is 409 (`stale_version`, with `latest`); a bad document or op is 422 naming the clip.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.edit import doc, editops, guests, perms, timelines
from studio.edit.models import Timeline, TimelineVersion
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["timeline"])

View = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(perms.TIMELINE_EDIT, project_param=None, project_from_item=True))]


class ClipNeedsLook(BaseModel):
    reason: str
    message: str
    suggest: dict[str, Any] | None = None


class TimelineOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    version: int = Field(description="0 until the first save.")
    doc: dict[str, Any]
    length_frames: int
    timecode: str
    needs_look: dict[str, ClipNeedsLook]
    via: str | None
    note: str | None
    saved_at: dt.datetime | None
    saved_by: uuid.UUID | None


class TimelineVersionOut(BaseModel):
    version: int
    based_on: int | None
    via: str
    note: str
    created_by: uuid.UUID | None
    created_at: dt.datetime
    length_frames: int
    clip_count: int


class TimelineVersionDoc(TimelineVersionOut):
    doc: dict[str, Any]


class TimelineEditsIn(BaseModel):
    base_version: int = Field(ge=0)
    ops: list[editops.Op] = Field(min_length=1, max_length=editops.MAX_OPS)
    note: str = Field("", max_length=500)
    via: Literal["editor", "copilot", "mcp"] = "editor"


class TimelineRestoreIn(BaseModel):
    version: int = Field(ge=1)
    base_version: int | None = Field(None, ge=0, description="The version the editor is looking at; "
                                                             "409 when it is no longer the latest.")


def timeline_out(db, project, t: Timeline, auth: Auth | None = None) -> TimelineOut:
    """The timeline at its latest version. Given `auth`, a guest gets `guests.doc_for_guest` (their shots
    only, each clip's place and source take) and none of the team's notes or needs-a-look."""
    n, tl = timelines.current_doc(db, t, project)
    v = timelines.version_row(db, t.id, n) if n else None
    if auth is not None and guests.is_guest(db, auth, project.id):
        return TimelineOut(id=t.id, project_id=t.project_id, name=t.name, version=n,
                           doc=guests.doc_for_guest(db, auth, project.id, tl.dump()), length_frames=tl.length,
                           timecode=doc.timecode(tl.length, tl.fps), needs_look={}, via=None, note=None,
                           saved_at=v.created_at if v else None, saved_by=None)
    looks = timelines.needs_look(db, project.id, tl)
    return TimelineOut(id=t.id, project_id=t.project_id, name=t.name, version=n, doc=tl.dump(),
                       length_frames=tl.length, timecode=doc.timecode(tl.length, tl.fps),
                       needs_look={k: ClipNeedsLook(**v_) for k, v_ in looks.items()},
                       via=v.via if v else None, note=v.note if v else None,
                       saved_at=v.created_at if v else None, saved_by=v.created_by if v else None)


def version_out(v: TimelineVersion, with_doc: bool = False, guest: tuple | None = None
                ) -> TimelineVersionOut | TimelineVersionDoc:
    """`guest` is (db, auth, project_id) for a guest: their shots only, no notes, no author."""
    tl = doc.parse(v.doc)
    if guest is not None:
        d = guests.doc_for_guest(*guest, tl.dump())
        base = dict(version=v.version, based_on=v.based_on, via="", note="", created_by=None,
                    created_at=v.created_at, length_frames=tl.length,
                    clip_count=sum(len(t["clips"]) for t in d["tracks"]))
        return TimelineVersionDoc(**base, doc=d) if with_doc else TimelineVersionOut(**base)
    base = dict(version=v.version, based_on=v.based_on, via=v.via, note=v.note, created_by=v.created_by,
                created_at=v.created_at, length_frames=tl.length, clip_count=len(tl.clips()))
    return TimelineVersionDoc(**base, doc=v.doc) if with_doc else TimelineVersionOut(**base)


def _guest(db, auth: Auth, project) -> tuple | None:
    return (db, auth, project.id) if guests.is_guest(db, auth, project.id) else None


def load_timeline(db, auth: Auth, timeline_id: uuid.UUID):
    t = db.get(Timeline, timeline_id)
    if t is None:
        raise not_found("No such timeline.")
    project = load_project(db, auth, t.project_id)
    return t, project


@router.get("/projects/{project_id}/timeline", openapi_extra={"x-agent-tool": {"name": "get_timeline", "kind": "read", "summary": "Open the timeline of project {project_id}"}})
def get_timeline(project_id: uuid.UUID, auth: View, db: DBDep) -> TimelineOut:
    project = load_project(db, auth, project_id)
    t = timelines.main_timeline(db, project, auth.user_id)
    return timeline_out(db, project, t, auth)


@router.get("/timelines/{timeline_id}/versions", openapi_extra={"x-agent-tool": {"name": "list_timeline_versions", "kind": "read", "summary": "List the versions of timeline {timeline_id}"}})
def list_versions(timeline_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[TimelineVersionOut]:
    t, project = load_timeline(db, auth, timeline_id)
    g = _guest(db, auth, project)
    return [version_out(v, guest=g) for v in timelines.versions(db, t.id)]


@router.get("/timelines/{timeline_id}/versions/{n}", openapi_extra={"x-agent-tool": {"name": "get_timeline_version", "kind": "read", "summary": "Open timeline version {n}"}})
def get_version(timeline_id: uuid.UUID, n: int, auth: ItemView, db: DBDep) -> TimelineVersionDoc:
    t, project = load_timeline(db, auth, timeline_id)
    v = timelines.version_row(db, t.id, n)
    if v is None:
        raise not_found(f"There is no version {n}.")
    return version_out(v, with_doc=True, guest=_guest(db, auth, project))


def _summary(ops: list[Any]) -> str:
    names = [o.op.replace("_", " ") for o in ops]
    head = ", ".join(dict.fromkeys(names))
    return head if len(head) <= 80 else head[:77] + "…"


def edit_via(auth: Any) -> str:
    """Who made the version, from the authenticated caller (copilot-and-mcp), never from the body: an API token
    is `mcp`, a verified copilot dispatch is `copilot`, anything else the editor."""
    if getattr(auth, "token_id", None) is not None:
        return "mcp"
    return "copilot" if getattr(auth, "agent", None) == "copilot" else "editor"


@router.post("/timelines/{timeline_id}/edits", openapi_extra={"x-agent-tool": {"name": "edit_timeline", "kind": "write", "summary": "Edit the timeline: {note}"}}, status_code=status.HTTP_201_CREATED)
def edit_timeline(timeline_id: uuid.UUID, body: TimelineEditsIn, auth: ItemEdit, db: DBDep) -> TimelineOut:
    t, project = load_timeline(db, auth, timeline_id)
    n, tl = timelines.current_doc(db, t, project)
    if body.base_version != n:
        raise ApiError(409, "stale_version", f"The timeline is at version {n}; your change was made on version "
                                             f"{body.base_version}. Reload and try again.", latest=n)
    try:
        new = editops.apply(tl, body.ops)
    except editops.OpFailed as e:
        extra = {"clip": e.clip} if e.clip else {}
        raise ApiError(422, "bad_op", e.message, op_index=e.index, **extra) from None
    via = edit_via(auth)
    v = timelines.save(db, auth, t, project, body.base_version, new, via=via,
                       note=body.note or _summary(body.ops))
    activity.record(db, auth, project.id, "edited", perms.TIMELINE, t.id,
                    f"{auth.user.name} edited the timeline ({_summary(body.ops)}) → v{v.version}",
                    {"version": v.version, "via": via, "ops": len(body.ops)})
    return timeline_out(db, project, t)


@router.post("/timelines/{timeline_id}/restore", openapi_extra={"x-agent-tool": {"name": "restore_timeline_version", "kind": "write", "summary": "Restore timeline version {version} as a new version"}}, status_code=status.HTTP_201_CREATED)
def restore_version(timeline_id: uuid.UUID, body: TimelineRestoreIn, auth: ItemEdit, db: DBDep) -> TimelineOut:
    t, project = load_timeline(db, auth, timeline_id)
    v = timelines.restore(db, auth, t, project, body.version, body.base_version)
    activity.record(db, auth, project.id, "restored", perms.TIMELINE, t.id,
                    f"{auth.user.name} restored timeline version {body.version} as v{v.version}",
                    {"version": v.version, "restored": body.version})
    return timeline_out(db, project, t)
