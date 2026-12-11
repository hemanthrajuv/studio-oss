# SPDX-License-Identifier: AGPL-3.0-or-later
"""Frame comments (frame-comments): pinned to a frame and point of one output version, with drawings in
0..1 coordinates, threads, resolve/reopen, and conversion to a projects-and-board task.

GET   /review/{kind}/{id}/comments    comments.create   open and resolved threads on this version, and a link
                                                        to the previous version's comments
POST  /review/{kind}/{id}/comments    comments.create   a comment (frame, point, drawing) or a reply (parent_id)
PATCH /comments/{id}                  comments.create   edit your own text; resolve or reopen a thread
POST  /comments/{id}/task             tasks.edit        a task tied to the comment's shot (tasks.assign to give
                                                        it to someone else), linked both ways

Clients with an account comment only on items shared with them (the subject resolver's share check).
Comments made through a client review link carry `client_round_id`; the team sees them marked "client".
"""
from __future__ import annotations

import datetime as dt
import math
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.people import shares
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.review import perms, subjects
from studio.review.models import Comment

router = APIRouter(tags=["review"])

ItemComment = Annotated[Auth, Depends(require(perms.COMMENTS_CREATE, project_param=None, project_from_item=True))]
ItemTasks = Annotated[Auth, Depends(require(perms.TASKS_EDIT, project_param=None, project_from_item=True))]

BODY_MAX = 5000
MAX_STROKES = 50
MAX_POINTS = 500


class Stroke(BaseModel):
    kind: Literal["line", "arrow", "circle", "rect"] = "line"
    points: list[tuple[float, float]] = Field(min_length=1, max_length=MAX_POINTS)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    width: float | None = Field(None, gt=0, le=0.1)

    @field_validator("points")
    @classmethod
    def inside(cls, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        for x, y in pts:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) or math.isnan(x) or math.isnan(y):
                raise ValueError("drawing coordinates are fractions of the frame, between 0 and 1")
        return pts


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=BODY_MAX)
    frame: int | None = Field(None, ge=0)
    x: float | None = Field(None, ge=0, le=1)
    y: float | None = Field(None, ge=0, le=1)
    drawing: list[Stroke] | None = Field(None, max_length=MAX_STROKES)
    parent_id: uuid.UUID | None = None


class CommentPatch(BaseModel):
    body: str | None = Field(None, min_length=1, max_length=BODY_MAX)
    resolved: bool | None = None


class TaskIn(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    assignee_id: uuid.UUID | None = None
    due_on: dt.date | None = None
    stage_id: uuid.UUID | None = Field(None, description="Leave out for the project's review stage.")


class CommentOut(BaseModel):
    id: uuid.UUID
    subject_kind: str
    subject_id: uuid.UUID
    frame: int | None
    time_s: float | None
    x: float | None
    y: float | None
    body: str
    drawing: list[dict[str, Any]] | None
    parent_id: uuid.UUID | None
    author: dict[str, Any]
    client: bool
    resolved_at: dt.datetime | None
    resolved_by: dict[str, Any] | None
    task: dict[str, Any] | None
    edited_at: dt.datetime | None
    created_at: dt.datetime
    replies: list[CommentOut] = []


class CommentsOut(BaseModel):
    open: list[CommentOut]
    resolved: list[CommentOut]
    previous: dict[str, Any] | None = Field(None, description="The version this one was made from, when it has comments.")


# --- helpers -----------------------------------------------------------------------------------------

def _names(db: DB, ids) -> dict[uuid.UUID, str]:
    from studio.db.models import User
    ids = {i for i in ids if i is not None}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _tasks(db: DB, ids) -> dict[uuid.UUID, dict[str, Any]]:
    from studio.projects.tasks import Task
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return {t.id: {"id": str(t.id), "title": t.title, "status": t.status,
                   "assignee_id": str(t.assignee_id) if t.assignee_id else None,
                   "due_on": t.due_on.isoformat() if t.due_on else None, "deleted": t.deleted_at is not None}
            for t in db.scalars(select(Task).where(Task.id.in_(ids)))}


def outs(db: DB, rows: list[Comment], fps: float | None) -> list[CommentOut]:
    names = _names(db, [c.author_user_id for c in rows] + [c.resolved_by for c in rows])
    tasks = _tasks(db, [c.task_id for c in rows])
    out = []
    for c in rows:
        author = ({"id": str(c.author_user_id), "name": names.get(c.author_user_id, "Someone")}
                  if c.author_user_id else {"id": None, "name": c.author_name or "Client"})
        out.append(CommentOut(
            id=c.id, subject_kind=c.subject_kind, subject_id=c.subject_id, frame=c.frame,
            time_s=round(c.frame / fps, 4) if c.frame is not None and fps else None, x=c.x, y=c.y, body=c.body,
            drawing=c.drawing, parent_id=c.parent_id, author=author, client=c.client_round_id is not None,
            resolved_at=c.resolved_at,
            resolved_by={"id": str(c.resolved_by), "name": names.get(c.resolved_by, "")} if c.resolved_by else None,
            task=tasks.get(c.task_id), edited_at=c.edited_at, created_at=c.created_at))
    return out


def threads(db: DB, s: subjects.Subject, *, client_round_id: uuid.UUID | None = None,
            client_only: bool = False) -> tuple[list[CommentOut], list[CommentOut]]:
    q = select(Comment).where(Comment.subject_kind == s.kind, Comment.subject_id == s.id)
    if client_only:
        q = q.where(Comment.client_round_id == client_round_id)
    rows = list(db.scalars(q.order_by(Comment.created_at)))
    by_id = {c.id: o for c, o in zip(rows, outs(db, rows, s.fps))}
    top = []
    for c in rows:
        if c.parent_id is None:
            top.append(by_id[c.id])
        elif c.parent_id in by_id:
            by_id[c.parent_id].replies.append(by_id[c.id])
    return [t for t in top if t.resolved_at is None], [t for t in top if t.resolved_at is not None]


def frame_count(s: subjects.Subject) -> int | None:
    if s.fps and s.duration:
        return max(1, math.ceil(s.fps * s.duration))
    return None


def check_place(s: subjects.Subject, frame: int | None, x: float | None, y: float | None) -> int | None:
    if (x is None) != (y is None):
        raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_point", "A point needs both x and y.")
    if not s.is_video:
        if frame not in (None, 0):
            raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_frame", "A still image has no frames to pick.")
        return None
    n = frame_count(s)
    if frame is not None and n is not None and frame >= n:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_frame", f"{s.label} has frames 0 to {n - 1}.")
    return frame


def create(db: DB, s: subjects.Subject, company_id: uuid.UUID, body: CommentIn, *, author_user_id=None,
           author_link_session_id=None, author_name: str | None = None, client_round_id=None) -> Comment:
    parent = None
    if body.parent_id is not None:
        parent = db.get(Comment, body.parent_id)
        if parent is None or (parent.subject_kind, parent.subject_id) != (s.kind, s.id) or parent.parent_id is not None:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_parent", "Reply to a comment on this same version.")
        if client_round_id is not None and parent.client_round_id != client_round_id:
            raise not_found("No such comment.")
    frame = None if parent else check_place(s, body.frame, body.x, body.y)
    c = Comment(company_id=company_id, project_id=s.project_id, subject_kind=s.kind, subject_id=s.id, frame=frame,
                x=None if parent else body.x, y=None if parent else body.y, body=body.body.strip(),
                drawing=None if parent or not body.drawing else [st.model_dump() for st in body.drawing],
                parent_id=parent.id if parent else None, author_user_id=author_user_id,
                author_link_session_id=author_link_session_id, author_name=author_name,
                client_round_id=client_round_id)
    db.add(c)
    db.flush()
    return c


def _load(db: DB, auth: Auth, comment_id: uuid.UUID) -> tuple[Comment, subjects.Subject]:
    c = db.get(Comment, comment_id)
    if c is None:
        raise not_found("No such comment.")
    s = subjects.get(db, auth, c.subject_kind, c.subject_id)  # project access, permission and shares
    return c, s


def _guest(auth: Auth, project_id: uuid.UUID) -> bool:
    return auth.project_id == project_id and shares.is_guest(auth.project_role)


def _previous(db: DB, auth: Auth, s: subjects.Subject) -> dict[str, Any] | None:
    p = subjects.previous(db, s)
    if p is None:
        return None
    k = subjects.kind_of(p.kind)
    if k is None or not k.can_see(db, auth, p):
        return None
    n = db.scalar(select(func.count()).select_from(Comment).where(Comment.subject_kind == p.kind,
                                                                    Comment.subject_id == p.id)) or 0
    return {"kind": p.kind, "id": str(p.id), "label": p.label, "comments": n} if n else None


# --- routes ------------------------------------------------------------------------------------------

@router.get("/review/{kind}/{subject_id}/comments", openapi_extra={"x-agent-tool": {"name": "list_comments", "kind": "read", "summary": "Read the comments on {kind} {subject_id}"}})
def list_comments(kind: str, subject_id: str, auth: ItemComment, db: DBDep) -> CommentsOut:
    s = subjects.get(db, auth, kind, subject_id)
    open_, resolved = threads(db, s)
    return CommentsOut(open=open_, resolved=resolved, previous=_previous(db, auth, s))


@router.post("/review/{kind}/{subject_id}/comments", openapi_extra={"x-agent-tool": {"name": "add_comment", "kind": "write", "summary": "Comment on {kind} {subject_id}"}}, status_code=201)
@activity.logged
def post_comment(kind: str, subject_id: str, body: CommentIn, auth: ItemComment, db: DBDep) -> CommentOut:
    s = subjects.get(db, auth, kind, subject_id)
    project = load_project(db, auth, s.project_id)
    c = create(db, s, project.company_id, body, author_user_id=auth.user_id)
    where = f" at frame {c.frame}" if c.frame is not None else ""
    activity.record(db, auth, s.project_id, "replied" if c.parent_id else "commented", s.kind, s.id,
                    f"{auth.user.name} {'replied on' if c.parent_id else 'commented on'} {s.label}{where}",
                    {"comment_id": str(c.id), "frame": c.frame})
    return outs(db, [c], s.fps)[0]


@router.patch("/comments/{comment_id}")
@activity.logged
def patch_comment(comment_id: uuid.UUID, body: CommentPatch, auth: ItemComment, db: DBDep) -> CommentOut:
    c, s = _load(db, auth, comment_id)
    now = dt.datetime.now(dt.UTC)
    if body.body is not None and body.body.strip() != c.body:
        if c.author_user_id != auth.user_id:
            raise ApiError(status.HTTP_403_FORBIDDEN, "not_yours", "You can only edit your own comments.")
        c.body, c.edited_at = body.body.strip(), now
    if body.resolved is not None:
        if c.parent_id is not None:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "reply", "Resolve the thread, not a reply.")
        if _guest(auth, s.project_id) and c.author_user_id != auth.user_id:
            raise ApiError(status.HTTP_403_FORBIDDEN, "not_yours", "You can only resolve your own comments.")
        if body.resolved and c.resolved_at is None:
            c.resolved_at, c.resolved_by = now, auth.user_id
            activity.record(db, auth, s.project_id, "resolved", s.kind, s.id,
                            f"{auth.user.name} resolved a comment on {s.label}", {"comment_id": str(c.id)})
        elif not body.resolved and c.resolved_at is not None:
            c.resolved_at, c.resolved_by = None, None
            activity.record(db, auth, s.project_id, "reopened", s.kind, s.id,
                            f"{auth.user.name} reopened a comment on {s.label}", {"comment_id": str(c.id)})
    db.flush()
    return outs(db, [c], s.fps)[0]


def _task_stage(db: DB, project_id: uuid.UUID, stage_id: uuid.UUID | None) -> uuid.UUID:
    if stage_id is not None:
        return stage_id
    from studio.projects.stages import live_stages
    live = live_stages(db, project_id)
    for kind in ("review", "generation"):
        st = next((x for x in live if x.kind == kind), None)
        if st is not None:
            return st.id
    if not live:
        raise ApiError(422, "no_stage", "This project has no stages to put a task in.")
    return live[0].id


@router.post("/comments/{comment_id}/task", status_code=201)
@activity.logged
def comment_to_task(comment_id: uuid.UUID, body: TaskIn, auth: ItemTasks, db: DBDep) -> CommentOut:
    from studio.projects import tasks
    c, s = _load(db, auth, comment_id)
    if c.task_id is not None:
        t = db.get(tasks.Task, c.task_id)
        if t is not None and t.deleted_at is None:
            raise ApiError(status.HTTP_409_CONFLICT, "has_task", "This comment already has a task.",
                           task_id=str(c.task_id))
    where = f", frame {c.frame}" if c.frame is not None else ""
    title = body.title or (c.body if len(c.body) <= 200 else c.body[:197] + "...")
    link = f"/p/{s.project_id}/review?{s.kind}={s.id}" + (f"&frame={c.frame}" if c.frame is not None else "") + \
        f"&comment={c.id}"
    notes = f"From a comment on {s.label}{where}: “{c.body}”\n{link}"
    data = tasks.TaskCreate(title=title.strip(), stage_id=_task_stage(db, s.project_id, body.stage_id),
                            notes=notes[:10_000], assignee_id=body.assignee_id, due_on=body.due_on,
                            link_type="shot" if s.shot_id else None, link_id=s.shot_id)
    t = tasks.create_task(s.project_id, data, auth, db)
    c.task_id = uuid.UUID(str(t["id"]))
    db.flush()
    activity.record(db, auth, s.project_id, "made_task", s.kind, s.id,
                    f"{auth.user.name} turned a comment on {s.label} into a task", {"comment_id": str(c.id),
                                                                                     "task_id": str(c.task_id)})
    return outs(db, [c], s.fps)[0]
