# SPDX-License-Identifier: AGPL-3.0-or-later
"""The usage ledger: who spent what, on which project and model (specs/usage-and-spend).

Every model call (and later every generation or render run) writes one `usage_events` row through
`record()`. Rows are append-only (the app role has no UPDATE or DELETE grant); a refund or other
correction is a new row with a negative amount that names the row it corrects (`correct()`).
An entry is keyed by (ref_kind, ref_id), e.g. ("model_call", <model_calls.id>), so writing the same
entry twice (a retried job, a replayed hook) is a no-op.
"""
from __future__ import annotations

import datetime as dt
import importlib
import logging
import uuid
from collections.abc import Callable
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB

from studio.usage.models import UsageEvent

log = logging.getLogger(__name__)

SOURCES = ("llm", "generation", "render", "other")


class UsageError(ValueError):
    pass


# Hooks run after a new entry with a project is written, in the same transaction:
# fn(db, project_id, stage_id). projects-and-board's budget alerts register here.
AFTER_RECORD: list[Callable] = []
HOOK_MODULES = ("studio.projects.budgets",)  # imported on first use so workers get the hooks too
_hooks_loaded = False


def after_record(fn: Callable) -> Callable:
    AFTER_RECORD.append(fn)
    return fn


def _run_hooks(db: DB, project_id, stage_id) -> None:
    global _hooks_loaded
    if not _hooks_loaded:
        for name in HOOK_MODULES:
            importlib.import_module(name)
        _hooks_loaded = True
    for fn in AFTER_RECORD:
        try:
            with db.begin_nested():  # best effort: a failing hook never loses the usage entry
                fn(db, project_id, stage_id)
        except Exception:
            log.exception("usage hook %s failed", getattr(fn, "__name__", fn))


def stage_of(db: DB, project_id, stage_kind: str | None) -> uuid.UUID | None:
    """The project's live stage of `stage_kind` (the first by position), or None."""
    if not project_id or not stage_kind:
        return None
    return db.scalar(text("select id from project_stages where project_id = :p and kind = :k "
                          "and removed_at is null order by position limit 1"),
                     {"p": str(project_id), "k": stage_kind})


def _dec(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def record(db: DB, *, company_id: uuid.UUID | str, source: str, provider: str, model: str,
           ref_kind: str, ref_id: str | uuid.UUID, cost_usd: Decimal | float | None = None,
           gpu_seconds: Decimal | float | None = None, ok: bool = True,
           project_id: uuid.UUID | str | None = None, user_id: uuid.UUID | str | None = None,
           at: dt.datetime | None = None, corrects_id: uuid.UUID | None = None,
           stage_kind: str | None = None, stage_id: uuid.UUID | str | None = None) -> uuid.UUID | None:
    """Append one usage entry in the caller's transaction (its company must be set).
    Returns the new entry's id, or None when an entry with the same (ref_kind, ref_id) exists.

    `stage_kind` (e.g. "script") names the stage the spend belongs to when the caller knows it; it is
    resolved to the project's stage of that kind (unknown or absent: no stage, shown as "Other")."""
    if source not in SOURCES:
        raise UsageError(f"unknown usage source {source!r}")
    if stage_id is None:
        stage_id = stage_of(db, project_id, stage_kind)
    row = db.execute(text("""
        insert into usage_events (company_id, project_id, user_id, at, source, provider, model, cost_usd,
                                  gpu_seconds, ok, ref_kind, ref_id, corrects_id, stage_id)
        values (:company_id, :project_id, :user_id, coalesce(:at, now()), :source, :provider, :model,
                :cost_usd, :gpu_seconds, :ok, :ref_kind, :ref_id, :corrects_id, :stage_id)
        on conflict (ref_kind, ref_id) do nothing
        returning id
    """), {"company_id": str(company_id), "project_id": str(project_id) if project_id else None,
           "user_id": str(user_id) if user_id else None, "at": at, "source": source,
           "provider": provider, "model": model, "cost_usd": _dec(cost_usd),
           "gpu_seconds": _dec(gpu_seconds), "ok": ok, "ref_kind": ref_kind, "ref_id": str(ref_id),
           "corrects_id": corrects_id, "stage_id": str(stage_id) if stage_id else None}).first()
    if row and project_id:
        _run_hooks(db, project_id, stage_id)
    return row[0] if row else None


def correct(db: DB, original_id: uuid.UUID, *, cost_usd: Decimal | float = 0,
            gpu_seconds: Decimal | float = 0, ref_kind: str = "correction",
            ref_id: str | uuid.UUID | None = None) -> uuid.UUID | None:
    """Add a correction (e.g. a provider refund) for an entry: a new entry with a negative amount
    that names the original, on the same workspace, project, person, provider and model.
    The original entry is never changed."""
    cost, gpu = _dec(cost_usd), _dec(gpu_seconds)
    if cost > 0 or gpu > 0 or (cost == 0 and gpu == 0):
        raise UsageError("a correction takes a negative cost or negative GPU seconds")
    orig = db.get(UsageEvent, original_id)
    if orig is None:
        raise UsageError("the entry to correct does not exist")
    if orig.corrects_id is not None:
        raise UsageError("correct the original entry, not a correction")
    return record(db, company_id=orig.company_id, source=orig.source, provider=orig.provider,
                  model=orig.model, cost_usd=cost, gpu_seconds=gpu, ok=True,
                  project_id=orig.project_id, user_id=orig.user_id, ref_kind=ref_kind, stage_id=orig.stage_id,
                  ref_id=ref_id or f"{original_id}:{uuid.uuid4()}", corrects_id=original_id)


def entries_for(db: DB, ref_kind: str, ref_id: str | uuid.UUID) -> list[UsageEvent]:
    return list(db.scalars(select(UsageEvent).where(UsageEvent.ref_kind == ref_kind,
                                                    UsageEvent.ref_id == str(ref_id))))
