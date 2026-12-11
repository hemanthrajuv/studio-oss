# SPDX-License-Identifier: AGPL-3.0-or-later
"""Review routes (under /api).

GET  /review/reasons                         projects.view        the fixed reason list, in chip order
GET  /review/{kind}/{id}                     projects.view        current verdict, history, flags, marks, check, comment counts
POST /review/{kind}/{id}/verdict             review.verdict       approve, or reject with a reason (flag)
GET  /projects/{id}/review-queue             review.queue.view    unreviewed and needs-a-look outputs, likely fails first
GET  /projects/{id}/flags                    review.queue.view    the project's flags, newest first
GET  /projects/{id}/review-gates             projects.view        gates with their approver
PUT  /projects/{id}/review-gates             review.gates.manage  turn a gate on or off, name its approver
GET  /review/compare?a=kind:id&b=kind:id     projects.view        both media, fps, duration and the lineage diff
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db.models import User
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.media import signing
from studio.people import shares
from studio.projects import activity
from studio.review import gates, perms, subjects, verdicts
from studio.review.models import AutoCheck, Comment, Flag, Mark, Verdict

router = APIRouter(tags=["review"])

ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemVerdict = Annotated[Auth, Depends(require(perms.VERDICT, project_param=None, project_from_item=True))]
QueueView = Annotated[Auth, Depends(require(perms.QUEUE_VIEW))]
ProjectView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
GatesManage = Annotated[Auth, Depends(require(perms.GATES_MANAGE))]


# --- shapes ------------------------------------------------------------------------------------------

class MediaOut(BaseModel):
    url: str
    expires_at: dt.datetime


class SubjectOut(BaseModel):
    kind: str
    id: uuid.UUID
    project_id: uuid.UUID
    shot_id: uuid.UUID | None
    label: str
    state: str
    is_video: bool
    fps: float | None
    duration: float | None
    source_keyframe_id: uuid.UUID | None
    media: MediaOut | None


class VerdictOut(BaseModel):
    id: uuid.UUID
    verdict: str
    reason: str | None
    reason_label: str | None
    note: str
    by: dict[str, Any] | None
    via: str
    flag_id: uuid.UUID | None = None
    created_at: dt.datetime


class FlagOut(BaseModel):
    id: uuid.UUID
    subject_kind: str
    subject_id: uuid.UUID
    shot_id: uuid.UUID | None
    verdict_id: uuid.UUID
    reason: str
    reason_label: str
    note: str
    by: dict[str, Any] | None
    lineage: dict[str, Any]
    prompt_version_id: uuid.UUID | None
    model: str | None
    trace_id: str | None
    status: str
    created_at: dt.datetime


class MarkOut(BaseModel):
    id: uuid.UUID
    mark: str
    because_kind: str
    because_id: uuid.UUID
    because_label: str | None
    created_at: dt.datetime


class CheckBrief(BaseModel):
    id: uuid.UUID
    status: str
    score: float | None
    passed: bool | None
    likely_fails: bool
    error: str | None


class ReviewOut(BaseModel):
    subject: SubjectOut
    current: VerdictOut | None
    history: list[VerdictOut]
    flags: list[FlagOut]
    marks: list[MarkOut]
    check: CheckBrief | None
    comments: dict[str, int]
    gate: dict[str, Any] | None = Field(None, description="The keyframe gate's state for this version.")


class VerdictIn(BaseModel):
    verdict: Literal["approved", "rejected"]
    reason: str | None = Field(None, description="One of GET /review/reasons; required to reject.")
    note: str = ""


class VerdictResult(BaseModel):
    verdict: VerdictOut
    flag: FlagOut | None
    marked: list[str]


class QueueItem(BaseModel):
    subject: SubjectOut
    shot_code: str | None
    current: VerdictOut | None
    needs_look: list[MarkOut]
    likely_fails: bool
    check: CheckBrief | None


class QueueOut(BaseModel):
    items: list[QueueItem]


class GateIn(BaseModel):
    gate: str = "keyframe_before_animate"
    enabled: bool | None = None
    approver_user_id: uuid.UUID | None = None
    approver_role: str | None = None
    set_approver: bool = Field(False, description="True to set the approver (both null = the generation stage's).")


class CompareSide(BaseModel):
    subject: SubjectOut


class DiffRow(BaseModel):
    field: str
    a: Any
    b: Any


class CompareOut(BaseModel):
    a: SubjectOut
    b: SubjectOut
    diff: list[DiffRow]


# --- helpers -----------------------------------------------------------------------------------------

def media_of(media_id: uuid.UUID | None) -> MediaOut | None:
    if media_id is None:
        return None
    url, expires = signing.sign(media_id)
    return MediaOut(url=url, expires_at=dt.datetime.fromtimestamp(expires, dt.UTC))


def subject_out(s: subjects.Subject) -> SubjectOut:
    return SubjectOut(kind=s.kind, id=s.id, project_id=s.project_id, shot_id=s.shot_id, label=s.label,
                      state=s.state, is_video=s.is_video, fps=s.fps, duration=s.duration,
                      source_keyframe_id=s.source_keyframe_id, media=media_of(s.media_id))


def people(db: DB, ids) -> dict[uuid.UUID, dict[str, Any]]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return {u.id: {"id": str(u.id), "name": u.name} for u in db.scalars(select(User).where(User.id.in_(ids)))}


def verdict_outs(db: DB, rows: list[Verdict], flags: dict[uuid.UUID, uuid.UUID] | None = None) -> list[VerdictOut]:
    who = people(db, [v.by_user_id for v in rows])
    flags = flags or {}
    return [VerdictOut(id=v.id, verdict=v.verdict, reason=v.reason_code,
                       reason_label=verdicts.REASONS.get(v.reason_code) if v.reason_code else None, note=v.note,
                       by=who.get(v.by_user_id), via=v.via, flag_id=flags.get(v.id), created_at=v.created_at)
            for v in rows]


def flag_outs(db: DB, rows: list[Flag]) -> list[FlagOut]:
    who = people(db, [f.by_user_id for f in rows])
    return [FlagOut(id=f.id, subject_kind=f.subject_kind, subject_id=f.subject_id, shot_id=f.shot_id,
                    verdict_id=f.verdict_id, reason=f.reason_code, reason_label=verdicts.REASONS[f.reason_code],
                    note=f.note, by=who.get(f.by_user_id), lineage=f.lineage, prompt_version_id=f.prompt_version_id,
                    model=f.model, trace_id=f.trace_id, status=f.status, created_at=f.created_at) for f in rows]


def mark_outs(db: DB, rows: list[Mark]) -> list[MarkOut]:
    out = []
    for m in rows:
        because = subjects.load(db, m.because_kind, m.because_id)
        out.append(MarkOut(id=m.id, mark=m.mark, because_kind=m.because_kind, because_id=m.because_id,
                           because_label=because.label if because else None, created_at=m.created_at))
    return out


def latest_checks(db: DB, refs: list[tuple[str, uuid.UUID]]) -> dict[tuple[str, uuid.UUID], AutoCheck]:
    if not refs:
        return {}
    rows = db.scalars(select(AutoCheck).where(AutoCheck.subject_id.in_({i for _, i in refs}))
                      .order_by(AutoCheck.created_at.desc()))
    out: dict[tuple[str, uuid.UUID], AutoCheck] = {}
    for c in rows:
        out.setdefault((c.subject_kind, c.subject_id), c)
    return out


def check_brief(c: AutoCheck | None) -> CheckBrief | None:
    if c is None:
        return None
    return CheckBrief(id=c.id, status=c.status, score=c.score, passed=c.passed,
                      likely_fails=c.status == "done" and c.passed is False, error=c.error)


def _guest(db: DB, auth: Auth, project_id: uuid.UUID) -> bool:
    return auth.project_id == project_id and shares.is_guest(auth.project_role)


# --- verdicts ----------------------------------------------------------------------------------------

@router.get("/review/reasons", openapi_extra={"x-agent-tool": {"name": "review_reasons", "kind": "read", "summary": "List the reasons a review can give"}})
def reasons(auth: ItemView) -> list[dict[str, str]]:
    return [{"code": k, "label": v} for k, v in verdicts.REASONS.items()]


@router.get("/review/{kind}/{subject_id}", openapi_extra={"x-agent-tool": {"name": "get_review", "kind": "read", "summary": "See the review of {kind} {subject_id}"}})
def get_review(kind: str, subject_id: str, auth: ItemView, db: DBDep) -> ReviewOut:
    s = subjects.get(db, auth, kind, subject_id)
    guest = _guest(db, auth, s.project_id)
    hist = verdicts.history(db, s.kind, s.id)
    flags = [] if guest else verdicts.flags_of(db, s.kind, s.id)
    by_verdict = {f.verdict_id: f.id for f in flags}
    outs = verdict_outs(db, hist, by_verdict)
    if guest:
        outs = [o.model_copy(update={"note": "", "by": None}) for o in outs]
    counts = dict(db.execute(select(Comment.resolved_at.is_(None), func.count())
                             .where(Comment.subject_kind == s.kind, Comment.subject_id == s.id,
                                    Comment.parent_id.is_(None))
                             .group_by(Comment.resolved_at.is_(None))).all())
    gate = None
    if s.kind == "keyframe" and not guest:
        from studio.db.models import Project
        project = db.get(Project, s.project_id)
        g = "keyframe_before_animate"
        ok, a = gates.is_open(db, project, g, s)
        gate = {"gate": g, "enabled": gates.enabled(db, project.id, g), "open": ok, "approver": a.out(db)}
    check = latest_checks(db, [(s.kind, s.id)]).get((s.kind, s.id))
    return ReviewOut(subject=subject_out(s), current=outs[0] if outs else None, history=outs,
                     flags=flag_outs(db, flags), marks=mark_outs(db, verdicts.open_marks(db, s.kind, s.id)),
                     check=None if guest else check_brief(check),
                     comments={"open": counts.get(True, 0), "resolved": counts.get(False, 0)}, gate=gate)


@router.post("/review/{kind}/{subject_id}/verdict", openapi_extra={"x-agent-tool": {"name": "review_verdict", "kind": "approve", "summary": "Mark {kind} {subject_id} {verdict}"}}, status_code=201)
@activity.logged
def post_verdict(kind: str, subject_id: str, body: VerdictIn, auth: ItemVerdict, db: DBDep) -> VerdictResult:
    s = subjects.get(db, auth, kind, subject_id)
    v, flag, marks = verdicts.record(db, auth, s, body.verdict, body.reason, body.note)
    return VerdictResult(verdict=verdict_outs(db, [v], {v.id: flag.id} if flag else None)[0],
                         flag=flag_outs(db, [flag])[0] if flag else None,
                         marked=[f"{m.subject_kind}:{m.subject_id}" for m in marks])


# --- queue and flags ---------------------------------------------------------------------------------

@router.get("/projects/{project_id}/review-queue", openapi_extra={"x-agent-tool": {"name": "review_queue", "kind": "read", "summary": "See what waits for review"}})
def review_queue(project_id: uuid.UUID, auth: QueueView, db: DBDep) -> QueueOut:
    project = load_project(db, auth, project_id)
    from studio.preproduction.order import film_order
    shots = film_order(db, project.id)
    order = {s.id: i for i, s in enumerate(shots)}
    codes = {s.id: s.code for s in shots}
    found = subjects.list_project(db, project.id)
    refs = [(s.kind, s.id) for s in found]
    cur = verdicts.current_many(db, refs)
    marks = verdicts.marked(db, project.id)
    checks = latest_checks(db, refs)
    items = []
    for s in found:
        v = cur.get((s.kind, s.id))
        m = marks.get((s.kind, s.id), [])
        if v is not None and not m:
            continue
        c = checks.get((s.kind, s.id))
        brief = check_brief(c)
        items.append((s, v, m, brief))
    items.sort(key=lambda t: (not (t[3] is not None and t[3].likely_fails), order.get(t[0].shot_id, 1 << 30),
                              t[0].created_at or dt.datetime.min.replace(tzinfo=dt.UTC)))
    return QueueOut(items=[QueueItem(subject=subject_out(s), shot_code=codes.get(s.shot_id),
                                     current=verdict_outs(db, [v])[0] if v else None, needs_look=mark_outs(db, m),
                                     likely_fails=bool(b and b.likely_fails), check=b) for s, v, m, b in items])


@router.get("/projects/{project_id}/flags")
def project_flags(project_id: uuid.UUID, auth: QueueView, db: DBDep,
                  status: str | None = Query(None, pattern="^(open|clustered|resolved)$")) -> list[FlagOut]:
    project = load_project(db, auth, project_id)
    q = select(Flag).where(Flag.project_id == project.id)
    if status:
        q = q.where(Flag.status == status)
    return flag_outs(db, list(db.scalars(q.order_by(Flag.created_at.desc()).limit(500))))


# --- gates -------------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/review-gates")
def get_gates(project_id: uuid.UUID, auth: ProjectView, db: DBDep) -> list[dict[str, Any]]:
    project = load_project(db, auth, project_id)
    return [gates.state(db, project, g) for g in gates.GATES]


@router.put("/projects/{project_id}/review-gates")
@activity.logged
def put_gates(project_id: uuid.UUID, body: GateIn, auth: GatesManage, db: DBDep) -> dict[str, Any]:
    project = load_project(db, auth, project_id)
    return gates.update_rule(db, auth, project, body.gate, enabled_=body.enabled,
                             approver_user_id=body.approver_user_id, approver_role=body.approver_role,
                             set_approver=body.set_approver or body.approver_user_id is not None
                             or body.approver_role is not None)


# --- compare -----------------------------------------------------------------------------------------

DIFF_FIELDS = ("prompt_typed", "prompt_sent", "presets", "references", "lock_versions", "model", "seed", "settings",
               "source_keyframe_id", "range", "motion_prompt")


def lineage_diff(a: dict[str, Any], b: dict[str, Any]) -> list[DiffRow]:
    rows = []
    for f in DIFF_FIELDS:
        if f not in a and f not in b:
            continue
        if a.get(f) != b.get(f):
            rows.append(DiffRow(field=f, a=a.get(f), b=b.get(f)))
    return rows


def _ref(raw: str) -> tuple[str, str]:
    kind, _, sid = raw.partition(":")
    if not kind or not sid:
        raise not_found("No such output.")
    return kind, sid


@router.get("/review/compare")
def compare(auth: ItemView, db: DBDep, a: str = Query(..., description="kind:id"),
            b: str = Query(..., description="kind:id")) -> CompareOut:
    sa = subjects.get(db, auth, *_ref(a))
    guest = _guest(db, auth, sa.project_id)
    sb = subjects.get(db, auth, *_ref(b))
    guest = guest or _guest(db, auth, sb.project_id)
    # Guests (clients) compare the pictures only: lineage holds prompts, presets and settings.
    return CompareOut(a=subject_out(sa), b=subject_out(sb),
                      diff=[] if guest else lineage_diff(sa.lineage, sb.lineage))
