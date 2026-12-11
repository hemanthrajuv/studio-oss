# SPDX-License-Identifier: AGPL-3.0-or-later
"""The logline brainstorm: ideas written by people or the model, edited, voted, kept, cut and chosen.

Nothing is deleted (cut is a status). Every change is an `idea_events` row: created, edited, kept,
cut, restored, chosen, unchosen, voted, unvoted. One idea per project is chosen (partial unique index).
"""
from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session as DB

from studio.writing.models import Idea, IdeaEvent, IdeaVote

STATUSES = ("idea", "kept", "cut")
MAX_LEN = 2000


class Invalid(ValueError):
    pass


def _clean(text: str | None) -> str:
    t = (text or "").strip()
    if not t:
        raise Invalid("A logline needs some text.")
    if len(t) > MAX_LEN:
        raise Invalid(f"A logline is at most {MAX_LEN} characters.")
    return t


def _event(db: DB, idea: Idea, action: str, by: uuid.UUID | None, old: str | None = None, new: str | None = None):
    db.add(IdeaEvent(company_id=idea.company_id, idea_id=idea.id, by=by, action=action, old_text=old, new_text=new))


def add(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, text: str, *, by: uuid.UUID | None,
        by_model: bool = False, model: str | None = None) -> Idea:
    idea = Idea(company_id=company_id, project_id=project_id, text=_clean(text),
                by_user_id=None if by_model else by, by_model=by_model, model=model, updated_by=None if by_model else by)
    db.add(idea)
    db.flush()
    _event(db, idea, "created", by, new=idea.text)
    db.flush()
    db.refresh(idea)
    return idea


def get(db: DB, project_id: uuid.UUID, idea_id: uuid.UUID) -> Idea | None:
    i = db.get(Idea, idea_id)
    return i if i is not None and i.project_id == project_id else None


def edit(db: DB, idea: Idea, text: str | None, status: str | None, by: uuid.UUID) -> list[str]:
    """Change the text and/or status. Editing makes the editor the latest author (the model's text stays
    in the history). Returns what changed."""
    changed = []
    if text is not None:
        t = _clean(text)
        if t != idea.text:
            _event(db, idea, "edited", by, old=idea.text, new=t)
            idea.text, idea.by_user_id = t, by
            changed.append("text")
    if status is not None:
        if status not in STATUSES:
            raise Invalid("Status is idea, kept or cut.")
        if status != idea.status:
            action = {"kept": "kept", "cut": "cut", "idea": "restored"}[status]
            _event(db, idea, action, by, old=idea.status, new=status)
            if status == "cut" and idea.chosen:
                idea.chosen = False
                _event(db, idea, "unchosen", by)
            idea.status = status
            changed.append("status")
    if changed:
        idea.updated_by = by
        idea.updated_at = sql_text("clock_timestamp()")
        db.flush()
        db.refresh(idea)
    return changed


def choose(db: DB, idea: Idea, by: uuid.UUID) -> Idea | None:
    """Make this the chosen logline; returns the idea that was chosen before, if another."""
    if idea.status == "cut":
        raise Invalid("A cut logline can't be chosen; restore it first.")
    if idea.chosen:
        return None
    before = db.scalar(select(Idea).where(Idea.project_id == idea.project_id, Idea.chosen.is_(True))
                       .with_for_update())
    if before is not None:
        before.chosen = False
        _event(db, before, "unchosen", by)
        db.flush()
    idea.chosen = True
    _event(db, idea, "chosen", by)
    db.flush()
    return before


def unchoose(db: DB, idea: Idea, by: uuid.UUID) -> bool:
    if not idea.chosen:
        return False
    idea.chosen = False
    _event(db, idea, "unchosen", by)
    db.flush()
    return True


def vote(db: DB, idea: Idea, user_id: uuid.UUID, on: bool) -> bool:
    """Add or remove the person's vote; returns whether anything changed."""
    if on:
        exists = db.get(IdeaVote, (idea.id, user_id))
        if exists:
            return False
        db.add(IdeaVote(company_id=idea.company_id, idea_id=idea.id, user_id=user_id))
        _event(db, idea, "voted", user_id)
    else:
        n = db.execute(delete(IdeaVote).where(IdeaVote.idea_id == idea.id, IdeaVote.user_id == user_id)).rowcount
        if not n:
            return False
        _event(db, idea, "unvoted", user_id)
    db.flush()
    return True


def listing(db: DB, project_id: uuid.UUID) -> list[Idea]:
    return list(db.scalars(select(Idea).where(Idea.project_id == project_id).order_by(Idea.created_at, Idea.id)))


def votes(db: DB, idea_ids: list[uuid.UUID], user_id: uuid.UUID) -> tuple[dict[uuid.UUID, int], set[uuid.UUID]]:
    if not idea_ids:
        return {}, set()
    counts = dict(db.execute(select(IdeaVote.idea_id, func.count()).where(IdeaVote.idea_id.in_(idea_ids))
                             .group_by(IdeaVote.idea_id)).all())
    mine = set(db.scalars(select(IdeaVote.idea_id).where(IdeaVote.idea_id.in_(idea_ids), IdeaVote.user_id == user_id)))
    return counts, mine


def history(db: DB, idea_id: uuid.UUID) -> list[IdeaEvent]:
    return list(db.scalars(select(IdeaEvent).where(IdeaEvent.idea_id == idea_id).order_by(IdeaEvent.at, IdeaEvent.id)))


__all__ = ["add", "edit", "choose", "unchoose", "vote", "listing", "votes", "history", "get", "Invalid"]
