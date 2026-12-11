# SPDX-License-Identifier: AGPL-3.0-or-later
"""The versioned-document engine, ported from prototype/server/films.py `Store` onto tables.

Rules kept from the prototype:
- Nothing is overwritten. Every draft, revision, hand edit, paste or import is a new version; only a
  version's `name` can change later (the database grants nothing else).
- A version records `based_on = {upstream item id: upstream approved version id}` when it is made.
- Approval points at one version; every approve and unapprove is kept in `item_approvals`.
- Notes are pinned to a version; the next version made in reply marks them done.
- Script items share one round counter across drafts and critiques (house numbering), and script
  versions take the industry revision colour of their number.
- Status is derived on read: working / empty / needs_a_look / approved / review.

The engine is generic over `kind`, so later stages (breakdown, cards) can reuse it.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session as DB

from studio.writing.models import ItemApproval, VersionNote, WorkItem, WorkVersion, WritingSettings

# Industry revision order (WGA, via Final Draft). Version n takes colour n-1.
REVISION_COLOURS = ["white", "blue", "pink", "yellow", "green", "goldenrod", "buff", "salmon", "cherry"]
ROLES = ("draft", "revision", "hand", "pasted", "imported")
ROUNDED_KINDS = {"script"}   # kinds whose versions take a round and a revision colour
WRITING_ITEMS = (("premise", "Premise", None), ("script", "Script", "premise"))


class NotFound(LookupError):
    pass


class Invalid(ValueError):
    pass


def colour(n: int) -> str:
    return REVISION_COLOURS[(n - 1) % len(REVISION_COLOURS)]


# ---------------------------------------------------------------- items

def item(db: DB, project_id: uuid.UUID, kind: str, key: str = "") -> WorkItem:
    it = db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == kind,
                                          WorkItem.key == key))
    if it is None:
        raise NotFound(f"no {kind} in this project")
    return it


def ensure_item(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, kind: str, title: str,
                upstream: WorkItem | None = None, key: str = "") -> WorkItem:
    it = db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == kind,
                                          WorkItem.key == key))
    if it is None:
        it = WorkItem(company_id=company_id, project_id=project_id, kind=kind, key=key, title=title,
                      upstream_item_id=upstream.id if upstream else None)
        db.add(it)
        db.flush()
    return it


def ensure_writing_items(db: DB, company_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, WorkItem]:
    out: dict[str, WorkItem] = {}
    for kind, title, up in WRITING_ITEMS:
        out[kind] = ensure_item(db, company_id, project_id, kind, title, out.get(up) if up else None)
    return out


def items(db: DB, project_id: uuid.UUID) -> list[WorkItem]:
    return list(db.scalars(select(WorkItem).where(WorkItem.project_id == project_id)
                           .order_by(WorkItem.created_at, WorkItem.kind, WorkItem.key)))


# ---------------------------------------------------------------- versions

def versions(db: DB, item_id: uuid.UUID) -> list[WorkVersion]:
    return list(db.scalars(select(WorkVersion).where(WorkVersion.item_id == item_id).order_by(WorkVersion.n)))


def latest(db: DB, item_id: uuid.UUID) -> WorkVersion | None:
    return db.scalar(select(WorkVersion).where(WorkVersion.item_id == item_id)
                     .order_by(WorkVersion.n.desc()).limit(1))


def version(db: DB, version_id: uuid.UUID, project_id: uuid.UUID | None = None) -> WorkVersion:
    v = db.get(WorkVersion, version_id)
    if v is None or (project_id is not None and v.project_id != project_id):
        raise NotFound("Version not found.")
    return v


def version_n(db: DB, item_id: uuid.UUID, n: int) -> WorkVersion:
    v = db.scalar(select(WorkVersion).where(WorkVersion.item_id == item_id, WorkVersion.n == n))
    if v is None:
        raise NotFound(f"no version {n}")
    return v


def next_round(db: DB, project_id: uuid.UUID) -> int:
    """Take the project's next script round (drafts and critiques share it). Locks the settings row."""
    ws = db.scalar(select(WritingSettings).where(WritingSettings.project_id == project_id)
                   .with_for_update())
    if ws is None:
        raise Invalid("this project's writing has not been started")
    ws.script_round += 1
    db.flush()
    return ws.script_round


def based_on(db: DB, it: WorkItem) -> dict[str, str | None]:
    if it.upstream_item_id is None:
        return {}
    up = db.get(WorkItem, it.upstream_item_id)
    return {str(up.id): str(up.approved_version_id) if up and up.approved_version_id else None}


def add_version(db: DB, it: WorkItem, body: str, *, role: str, by_user_id: uuid.UUID | None = None,
                by_model: bool = False, changes: str = "", data: Any = None, lineage: dict | None = None,
                name: str | None = None, notes_done: Iterable[uuid.UUID] = ()) -> WorkVersion:
    """Append a version to an item. `notes_done` are notes this version answers (marked done by it)."""
    if role not in ROLES:
        raise Invalid(f"role must be one of {', '.join(ROLES)}")
    if not body or not body.strip():
        raise Invalid("a version needs some text")
    # lock the item so two writers never take the same number
    db.execute(select(WorkItem.id).where(WorkItem.id == it.id).with_for_update())
    n = (db.scalar(select(func.max(WorkVersion.n)).where(WorkVersion.item_id == it.id)) or 0) + 1
    rounded = it.kind in ROUNDED_KINDS
    v = WorkVersion(company_id=it.company_id, item_id=it.id, project_id=it.project_id, n=n,
                    round=next_round(db, it.project_id) if rounded else None, role=role,
                    name=(name or "").strip() or None, body=body if body.endswith("\n") else body + "\n",
                    changes=changes or "", data=data, by_user_id=by_user_id, by_model=by_model,
                    based_on=based_on(db, it), lineage=lineage or {}, colour=colour(n) if rounded else None)
    db.add(v)
    db.flush()
    done = list(notes_done)
    if done:
        mark_notes_done(db, done, v.id)
    return v


def rename(db: DB, v: WorkVersion, name: str | None) -> WorkVersion:
    v.name = (name or "").strip() or None
    db.flush()
    return v


# ---------------------------------------------------------------- approvals

def current_approval(db: DB, item_id: uuid.UUID) -> ItemApproval | None:
    return db.scalar(select(ItemApproval).where(ItemApproval.item_id == item_id, ItemApproval.ended_at.is_(None)))


ApprovedFn = Callable[[DB, WorkItem, WorkVersion, "uuid.UUID | None"], None]
_ON_APPROVED: dict[str, list[ApprovedFn]] = {}


def on_approved(kind: str, fn: ApprovedFn) -> None:
    """Run `fn(db, item, version, by)` in the approval's transaction whenever a version of `kind` is
    approved (later stages react: shots of a re-approved scene card need a look, research starts)."""
    fns = _ON_APPROVED.setdefault(kind, [])
    key = (fn.__module__, fn.__qualname__)  # tests re-import modules; register each function once
    if all((f.__module__, f.__qualname__) != key for f in fns):
        fns.append(fn)


def approve(db: DB, it: WorkItem, v: WorkVersion, by: uuid.UUID | None) -> ItemApproval:
    from studio.agent import scope as run_scope
    run_scope.check("approve", target=str(v.id))  # a workflow run never approves (agent-security 3.3)
    if v.item_id != it.id:
        raise Invalid("that version belongs to another item")
    db.execute(select(WorkItem.id).where(WorkItem.id == it.id).with_for_update())
    _end_approval(db, it, by)
    a = ItemApproval(company_id=it.company_id, item_id=it.id, version_id=v.id, approved_by=by)
    db.add(a)
    it.approved_version_id = v.id
    db.flush()
    for fn in _ON_APPROVED.get(it.kind, []):
        fn(db, it, v, by)
    return a


def unapprove(db: DB, it: WorkItem, by: uuid.UUID | None) -> None:
    from studio.agent import scope as run_scope
    run_scope.check("reject", target=str(it.id))  # nor withdraws an approval (agent-security 3.3)
    db.execute(select(WorkItem.id).where(WorkItem.id == it.id).with_for_update())
    _end_approval(db, it, by)
    it.approved_version_id = None
    db.flush()


def _end_approval(db: DB, it: WorkItem, by: uuid.UUID | None) -> None:
    db.execute(update(ItemApproval).where(ItemApproval.item_id == it.id, ItemApproval.ended_at.is_(None))
               .values(ended_at=text("clock_timestamp()"), ended_by=by))


def approval_history(db: DB, item_id: uuid.UUID) -> list[ItemApproval]:
    return list(db.scalars(select(ItemApproval).where(ItemApproval.item_id == item_id)
                           .order_by(ItemApproval.approved_at)))


# ---------------------------------------------------------------- notes

def add_note(db: DB, v: WorkVersion, note_text: str, by: uuid.UUID | None, quote: str | None = None,
             line_from: int | None = None, line_to: int | None = None) -> VersionNote:
    if not note_text or not note_text.strip():
        raise Invalid("empty note")
    n = VersionNote(company_id=v.company_id, version_id=v.id, text=note_text.strip(),
                    quote=(quote or "").strip() or None, line_from=line_from, line_to=line_to, by=by)
    db.add(n)
    db.flush()
    return n


def notes(db: DB, version_id: uuid.UUID) -> list[VersionNote]:
    return list(db.scalars(select(VersionNote).where(VersionNote.version_id == version_id)
                           .order_by(VersionNote.at)))


def open_notes(db: DB, version_id: uuid.UUID) -> list[VersionNote]:
    return [n for n in notes(db, version_id) if n.done_at is None]


def mark_notes_done(db: DB, note_ids: Iterable[uuid.UUID], by_version_id: uuid.UUID | None) -> None:
    ids = list(note_ids)
    if ids:
        db.execute(update(VersionNote).where(VersionNote.id.in_(ids), VersionNote.done_at.is_(None))
                   .values(done_by_version_id=by_version_id, done_at=text("clock_timestamp()")))


# ---------------------------------------------------------------- derived status

def running_items(db: DB, project_id: uuid.UUID) -> set[str]:
    """Item ids with a `writing.*` job queued or running (jobs carry `item_id` in their input)."""
    rows = db.execute(text(
        "SELECT DISTINCT input->>'item_id' FROM jobs WHERE project_id = :p AND kind LIKE 'writing.%' "
        "AND state IN ('queued', 'running') AND input ? 'item_id'"), {"p": project_id})
    return {r[0] for r in rows if r[0]}


def needs_a_look_reason(db: DB, it: WorkItem, latest_v: WorkVersion | None = None) -> str | None:
    """Why the latest version needs a look: it was made from an upstream version that is no longer
    the approved one (films.py `stale`). None when it does not."""
    if it.upstream_item_id is None:
        return None
    latest_v = latest_v or latest(db, it.id)
    if latest_v is None:
        return None
    up = db.get(WorkItem, it.upstream_item_id)
    if up is None or up.approved_version_id is None:
        return None
    key = str(up.id)
    if key not in (latest_v.based_on or {}):
        return None
    seen = latest_v.based_on.get(key)
    if seen is None or seen == str(up.approved_version_id):
        return None  # as in films.py: made before any upstream approval is not stale
    up_v = db.get(WorkVersion, up.approved_version_id)
    old = db.get(WorkVersion, uuid.UUID(seen))
    what = up.title.lower()
    return f"Written from {what} v{old.n if old else '?'}; {what} v{up_v.n} is approved now."


def status(db: DB, it: WorkItem, running: set[str] | None = None) -> str:
    if running is not None and str(it.id) in running:
        return "working"
    latest_v = latest(db, it.id)
    if latest_v is None:
        return "empty"
    if needs_a_look_reason(db, it, latest_v):
        return "needs_a_look"
    if it.approved_version_id == latest_v.id:
        return "approved"
    return "review"
