# SPDX-License-Identifier: AGPL-3.0-or-later
"""Story facts: decided / true / open on purpose, kept as canon (ported from films.py refs of kind fact).

A fact is added once per project (text compared ignoring case and surrounding spaces); proposing it
again returns the existing fact. Only kept facts reach the prompts. Every change is in `fact_events`.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session as DB

from studio.writing.models import FactEvent, StoryFact
from studio.writing.prompts import Fact

KINDS = ("decided", "true", "open")
STATUSES = ("proposed", "kept", "skipped")
ORIGINS = ("version", "critique", "hand", "research")
TRACKED = ("text", "kind", "status", "where_ref", "source")


class Invalid(ValueError):
    pass


def _norm(s: str) -> str:
    return s.strip().lower()


def find(db: DB, project_id: uuid.UUID, fact_text: str) -> StoryFact | None:
    return db.scalar(select(StoryFact).where(StoryFact.project_id == project_id,
                                             func.lower(func.btrim(StoryFact.text)) == _norm(fact_text)))


def add(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, fact_text: str, kind: str = "decided", *,
        where: str = "", source: str | None = None, status: str = "proposed", origin_type: str = "hand",
        origin_id: uuid.UUID | None = None, by: uuid.UUID | None = None) -> tuple[StoryFact, bool]:
    """(fact, created). A fact whose text the project already has is returned unchanged."""
    fact_text = (fact_text or "").strip()
    if not fact_text:
        raise Invalid("A fact needs some text.")
    if kind not in KINDS:
        raise Invalid("A fact is decided, true, or open on purpose.")
    if status not in STATUSES:
        raise Invalid("Status must be proposed, kept or skipped.")
    if origin_type not in ORIGINS:
        raise Invalid("Unknown origin.")
    new_id = db.scalar(insert(StoryFact).values(
        company_id=company_id, project_id=project_id, text=fact_text, kind=kind, where_ref=(where or "").strip(),
        source=(source or "").strip() or None, status=status, origin_type=origin_type, origin_id=origin_id,
        created_by=by,
    ).on_conflict_do_nothing().returning(StoryFact.id))
    if new_id is None:
        return find(db, project_id, fact_text), False
    fact = db.get(StoryFact, new_id)
    db.add(FactEvent(company_id=company_id, fact_id=new_id, by=by, field="created", old=None,
                     new=f"{kind}: {fact_text}"))
    db.flush()
    return fact, True


def propose(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, items: Iterable[dict], *, origin_type: str,
            origin_id: uuid.UUID | None, by: uuid.UUID | None = None) -> list[StoryFact]:
    """Add facts proposed by a version or critique (normalised {text, kind, where}); existing ones
    are left as they are. Returns the facts this call created."""
    created = []
    for item in items:
        fact, new = add(db, company_id, project_id, item["text"], item.get("kind", "decided"),
                        where=item.get("where", ""), status="proposed", origin_type=origin_type,
                        origin_id=origin_id, by=by)
        if new:
            created.append(fact)
    return created


def get(db: DB, project_id: uuid.UUID, fact_id: uuid.UUID) -> StoryFact | None:
    f = db.get(StoryFact, fact_id)
    return f if f is not None and f.project_id == project_id else None


def update(db: DB, fact: StoryFact, changes: dict, by: uuid.UUID | None) -> list[str]:
    """Apply changes to text / kind / status / where_ref / source, recording each in the history.
    Returns the fields that changed. Raises Invalid (also for a text another fact already has)."""
    changed = []
    for field in TRACKED:
        if field not in changes or changes[field] is None and field in ("text", "kind", "status"):
            continue
        new = changes[field]
        new = new.strip() if isinstance(new, str) else new
        if field == "text" and not new:
            raise Invalid("A fact needs some text.")
        if field == "kind" and new not in KINDS:
            raise Invalid("A fact is decided, true, or open on purpose.")
        if field == "status" and new not in STATUSES:
            raise Invalid("Status must be proposed, kept or skipped.")
        if field == "source":
            new = new or None
        if field == "where_ref":
            new = new or ""
        old = getattr(fact, field)
        if old == new:
            continue
        if field == "text" and _norm(old) != _norm(new):
            other = find(db, fact.project_id, new)
            if other is not None and other.id != fact.id:
                raise Invalid("The project already has that fact.")
        setattr(fact, field, new)
        db.add(FactEvent(company_id=fact.company_id, fact_id=fact.id, by=by, field=field, old=old, new=new))
        changed.append(field)
    if changed:
        fact.updated_at = sql_text("clock_timestamp()")
        db.flush()
        db.refresh(fact)
    return changed


def listing(db: DB, project_id: uuid.UUID, status: str | None = None) -> list[StoryFact]:
    q = select(StoryFact).where(StoryFact.project_id == project_id)
    if status:
        q = q.where(StoryFact.status == status)
    return list(db.scalars(q.order_by(StoryFact.created_at)))


def kept(db: DB, project_id: uuid.UUID) -> list[StoryFact]:
    return listing(db, project_id, "kept")


def canon(db: DB, project_id: uuid.UUID) -> list[Fact]:
    """The kept facts, as the prompts take them."""
    return [Fact(f.text, f.kind, f.source) for f in kept(db, project_id)]


def history(db: DB, fact_id: uuid.UUID) -> list[FactEvent]:
    return list(db.scalars(select(FactEvent).where(FactEvent.fact_id == fact_id).order_by(FactEvent.at, FactEvent.id)))
