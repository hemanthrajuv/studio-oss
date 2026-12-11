# SPDX-License-Identifier: AGPL-3.0-or-later
"""The activity log: an append-only record of who changed what in a project, and when.

`record()` is the only writer. Every route that changes a project's content, stages, gates, tasks,
members, shares or budget calls it in the same transaction as the change. The database refuses UPDATE
and DELETE on `activity` for the app role, so entries are permanent.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, insert, literal_column
from sqlalchemy.orm import Session as DB

from studio.projects.models import Activity

VIAS = ("app", "copilot", "token", "system")
_VIA_FROM_PRINCIPAL = {"session": "app", "app": "app", "copilot": "copilot", "token": "token",
                       "system": "system"}
CURRENT_COMPANY = literal_column("nullif(current_setting('app.company_id', true), '')::uuid")


def actor_and_via(principal: Any) -> tuple[uuid.UUID | None, str]:
    """(actor user id, via) for a principal: people-and-roles' Principal, the foundations Auth, or None
    for the system itself."""
    if principal is None:
        return None, "system"
    user_id = getattr(principal, "user_id", None)
    if user_id is None and getattr(principal, "user", None) is not None:
        user_id = principal.user.id
    via = _VIA_FROM_PRINCIPAL.get(str(getattr(principal, "via", "app") or "app"), "app")
    if getattr(principal, "agent", None) == "copilot":  # copilot-and-mcp: a confirmed copilot action
        via = "copilot"
    return user_id, via


def record(db: DB, principal: Any, project_id: uuid.UUID, verb: str, item_type: str,
           item_id: Any, summary: str, data: dict | None = None) -> int:
    """Append one entry to the project's activity log; returns its id.

    `verb` is a short past-tense word ("created", "renamed", "assigned", "passed"), `item_type` a
    registered item type or one of this change's own ("project", "stage", "gate", "task", "member",
    "share", "budget"), `summary` one line a person reads ("Ana renamed Premise to Concept").
    """
    actor_id, via = actor_and_via(principal)
    from studio.tokens.bearer import agent_label  # copilot-and-mcp: "via copilot" / "via MCP (<token>)"
    label = agent_label(principal)
    if label:
        summary, data = f"{summary} ({label})", {**(data or {}), "agent": label}
    return db.execute(insert(Activity).values(
        company_id=CURRENT_COMPANY, project_id=project_id, actor_id=actor_id, via=via, verb=verb,
        item_type=item_type, item_id=None if item_id is None else str(item_id),
        summary=summary[:500], data=data or {},
    ).returning(Activity.id)).scalar_one()


def logged(fn):
    """Mark a mutating route under /projects/{project_id} as one that calls `record()`.

    The coverage test (tests/test_activity.py) fails for any such route that is neither
    `logged` nor `not_logged`. Put it directly under the `@router.<method>(...)` line."""
    fn.__activity__ = "logged"
    return fn


def not_logged(reason: str):
    """Mark a mutating route under /projects/{project_id} that deliberately writes no activity."""
    def mark(fn):
        fn.__activity__ = f"not logged: {reason}"
        return fn
    return mark


def count(db: DB, project_id: uuid.UUID) -> int:
    return db.scalar(func.count(Activity.id).select().where(Activity.project_id == project_id)) or 0


# --- item links ----------------------------------------------------------------------------------
# item_type -> fn(db, project, ids: list[str]) -> {id: (title, url, removed)}
LinkFn = Any
_LINKS: dict[str, LinkFn] = {}


def register_link(item_type: str, fn: LinkFn | None = None):
    """Register how activity entries about `item_type` link to their item: `fn(db, project, ids)`
    returns `{id: (title, url, removed)}`; ids missing from the result show as removed."""
    def add(f):
        if item_type in _LINKS:
            raise ValueError(f"activity link for {item_type!r} is already registered")
        _LINKS[item_type] = f
        return f
    return add(fn) if fn is not None else add


def resolve_links(db: DB, project, rows) -> dict[tuple[str, str | None], tuple[str | None, str | None, bool]]:
    by_type: dict[str, set[str]] = {}
    for r in rows:
        if r.item_id is not None:
            by_type.setdefault(r.item_type, set()).add(r.item_id)
    out: dict = {}
    for item_type, ids in by_type.items():
        fn = _LINKS.get(item_type)
        found = fn(db, project, sorted(ids)) if fn else None
        for i in ids:
            if found is None:
                out[(item_type, i)] = (None, None, False)
            else:
                out[(item_type, i)] = found.get(i, (None, None, True))
    return out


def _uuids(ids: list[str]) -> list[uuid.UUID]:
    out = []
    for i in ids:
        try:
            out.append(uuid.UUID(i))
        except ValueError:
            pass
    return out


@register_link("project")
def _project_links(db: DB, project, ids):
    return {str(project.id): (project.title, f"/p/{project.id}", False)} if str(project.id) in ids else {}


def _stage_links(db: DB, project, ids, page: str):
    from sqlalchemy import select

    from studio.projects.models import ProjectStage
    rows = db.scalars(select(ProjectStage).where(ProjectStage.project_id == project.id,
                                                 ProjectStage.id.in_(_uuids(ids))))
    return {str(s.id): (s.gate if page == "gate" and s.gate else s.name,
                        f"/p/{project.id}" + ("/settings/stages" if page == "stage" else f"?stage={s.id}"),
                        s.removed_at is not None) for s in rows}


register_link("stage", lambda db, project, ids: _stage_links(db, project, ids, "stage"))
register_link("gate", lambda db, project, ids: _stage_links(db, project, ids, "gate"))
