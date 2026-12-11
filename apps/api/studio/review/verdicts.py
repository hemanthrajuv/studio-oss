# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verdicts, flags and needs-a-look marks (take-review).

`record()` runs in the caller's transaction: it appends the verdict (superseding the current one), on a
rejection writes the flag with a snapshot of the subject's lineage, marks every output made from a
subject whose approval was replaced by a rejection, clears marks on re-approval, writes the activity
entry, and fires `verdict_recorded` / `flag_created` after commit.
"""
from __future__ import annotations

import copy
import datetime as dt
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DB

from studio.projects import activity
from studio.projects.errors import ApiError
from studio.review import events, subjects
from studio.review.models import Flag, Mark, Verdict

# Fixed reasons, from craft/house-lessons.md. The order is the order of the chips.
REASONS: dict[str, str] = {
    "looks_at_lens": "Looks at the lens",
    "wrong_outfit": "Wrong outfit",
    "duplicate_props": "Duplicate props",
    "face_morph": "Face morph",
    "wrong_scale": "Wrong scale",
    "continuity": "Continuity break",
    "other": "Other",
}
VERDICTS = ("approved", "rejected")
NOTE_MAX = 2000


def current(db: DB, kind: str, subject_id: uuid.UUID) -> Verdict | None:
    return db.scalar(select(Verdict).where(Verdict.subject_kind == kind, Verdict.subject_id == subject_id)
                     .order_by(Verdict.created_at.desc(), Verdict.id.desc()).limit(1))


def history(db: DB, kind: str, subject_id: uuid.UUID) -> list[Verdict]:
    """Every verdict on the subject, newest first."""
    return list(db.scalars(select(Verdict).where(Verdict.subject_kind == kind, Verdict.subject_id == subject_id)
                           .order_by(Verdict.created_at.desc(), Verdict.id.desc())))


def current_many(db: DB, refs: list[tuple[str, uuid.UUID]]) -> dict[tuple[str, uuid.UUID], Verdict]:
    """The current verdict of each (kind, id) that has one."""
    if not refs:
        return {}
    ids = {i for _, i in refs}
    rows = db.scalars(select(Verdict).where(Verdict.subject_id.in_(ids))
                      .order_by(Verdict.created_at.desc(), Verdict.id.desc()))
    out: dict[tuple[str, uuid.UUID], Verdict] = {}
    for v in rows:
        out.setdefault((v.subject_kind, v.subject_id), v)
    return out


def flags_of(db: DB, kind: str, subject_id: uuid.UUID) -> list[Flag]:
    return list(db.scalars(select(Flag).where(Flag.subject_kind == kind, Flag.subject_id == subject_id)
                           .order_by(Flag.created_at.desc())))


def open_marks(db: DB, kind: str, subject_id: uuid.UUID) -> list[Mark]:
    return list(db.scalars(select(Mark).where(Mark.subject_kind == kind, Mark.subject_id == subject_id,
                                              Mark.cleared_at.is_(None)).order_by(Mark.created_at)))


def marked(db: DB, project_id: uuid.UUID) -> dict[tuple[str, uuid.UUID], list[Mark]]:
    out: dict[tuple[str, uuid.UUID], list[Mark]] = {}
    for m in db.scalars(select(Mark).where(Mark.project_id == project_id, Mark.cleared_at.is_(None))
                        .order_by(Mark.created_at)):
        out.setdefault((m.subject_kind, m.subject_id), []).append(m)
    return out


def check_input(verdict: str, reason: str | None, note: str) -> tuple[str | None, str]:
    """(reason, note) to store, or a 400 naming what is wrong."""
    note = (note or "").strip()
    if verdict not in VERDICTS:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_verdict", "A verdict is either approved or rejected.")
    if len(note) > NOTE_MAX:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "note_too_long", f"Keep the note under {NOTE_MAX} characters.")
    if verdict == "approved":
        return None, note
    if reason is None:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "reason_required", "Pick a reason for the rejection.",
                       reasons=list(REASONS))
    if reason not in REASONS:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_reason", f"Unknown reason {reason!r}.",
                       reasons=list(REASONS))
    if reason == "other" and not note:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "note_required", "What was wrong? Add a note when the reason "
                       "is \"other\".")
    return reason, note


def _summary(name: str, s: subjects.Subject, verdict: str, reason: str | None) -> str:
    if verdict == "approved":
        return f"{name} approved {s.label}"
    return f"{name} rejected {s.label}: {REASONS[reason or 'other'].lower()}"


def record(db: DB, auth, s: subjects.Subject, verdict: str, reason: str | None = None,
           note: str = "") -> tuple[Verdict, Flag | None, list[Mark]]:
    reason, note = check_input(verdict, reason, note)
    before = current(db, s.kind, s.id)
    via = activity.actor_and_via(auth)[1]
    v = Verdict(company_id=_company(db), project_id=s.project_id, subject_kind=s.kind, subject_id=s.id,
                verdict=verdict, reason_code=reason, note=note, by_user_id=auth.user_id, via=via,
                supersedes_id=before.id if before else None)
    db.add(v)
    db.flush()
    flag = None
    marks: list[Mark] = []
    now = dt.datetime.now(dt.UTC)
    if verdict == "rejected":
        flag = Flag(company_id=v.company_id, project_id=s.project_id, verdict_id=v.id, subject_kind=s.kind,
                    subject_id=s.id, shot_id=s.shot_id, reason_code=reason, note=note, by_user_id=auth.user_id,
                    lineage=copy.deepcopy(s.lineage), prompt_version_id=s.prompt_version_id, model=s.model,
                    trace_id=s.trace_id)
        db.add(flag)
        if before is not None and before.verdict == "approved":
            for d in subjects.made_from(db, s.kind, s.id):
                m = Mark(company_id=v.company_id, project_id=d.project_id, subject_kind=d.kind, subject_id=d.id,
                         because_kind=s.kind, because_id=s.id, because_verdict_id=v.id)
                db.add(m)
                marks.append(m)
    else:
        # A re-approval clears the subject's own marks and the marks its revoked approval caused.
        db.execute(update(Mark).where(Mark.subject_kind == s.kind, Mark.subject_id == s.id,
                                      Mark.cleared_at.is_(None)).values(cleared_at=now))
        db.execute(update(Mark).where(Mark.because_kind == s.kind, Mark.because_id == s.id,
                                      Mark.cleared_at.is_(None)).values(cleared_at=now))
    db.flush()
    data: dict[str, Any] = {"subject_kind": s.kind, "verdict_id": str(v.id)}
    if reason:
        data["reason"] = reason
    if flag is not None:
        data["flag_id"] = str(flag.id)
    if marks:
        data["marked"] = [f"{m.subject_kind}:{m.subject_id}" for m in marks]
    activity.record(db, auth, s.project_id, verdict, s.kind, s.id, _summary(auth.user.name, s, verdict, reason),
                    data)
    payload = {"company_id": str(v.company_id), "project_id": str(s.project_id), "subject_kind": s.kind,
               "subject_id": str(s.id), "verdict_id": str(v.id), "verdict": verdict, "reason": reason,
               "by_user_id": str(auth.user_id)}
    events.after_commit(db, "verdict_recorded", payload)
    if flag is not None:
        events.after_commit(db, "flag_created", {**payload, "flag_id": str(flag.id),
                                                 "shot_id": str(s.shot_id) if s.shot_id else None})
    return v, flag, marks


def _company(db: DB) -> uuid.UUID:
    from sqlalchemy import text
    return uuid.UUID(db.execute(text("select current_setting('app.company_id')")).scalar())
