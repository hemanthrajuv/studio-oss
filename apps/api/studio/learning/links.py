# SPDX-License-Identifier: AGPL-3.0-or-later
"""Subject links (learning-loop 3.2): an output's trace, and what review adds to it.

A job's trace has the job's id, so the trace of a keyframe or take is the job of the generation run that
made it (`generation_runs.job_id`). Review's events then add to that trace:
  - `verdict_recorded` appends a `human` span (the verdict, reason and who); a rejection flags the
    generation span that produced the output;
  - `check_finished` appends a `judge` span (score, pass, judge model, the check's own job trace); a failed
    check flags the generation span too.
Subscribers never raise into review (its bus logs failures) and write in their own transactions.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from sqlalchemy import text

from studio.db import owner_engine, tenant_session
from studio.learning.models import Trace, TraceSpan

log = logging.getLogger("studio.traces")
OUTPUT_TABLES = {"keyframe": "keyframes", "take": "takes"}


def run_trace_id(db, run_id) -> str | None:
    """The trace id of a generation run (its job's id), or None when the run has no traced job."""
    if run_id is None:
        return None
    q = text("select t.id from generation_runs r join traces t on t.id = r.job_id where r.id = :r")
    if db is None:
        with owner_engine().connect() as c:
            tid = c.execute(q, {"r": str(run_id)}).scalar()
    else:
        tid = db.execute(q, {"r": str(run_id)}).scalar()
    return str(tid) if tid else None


def subject_trace(kind: str, subject_id: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(company id, trace id) of the trace that produced a keyframe or take."""
    table = OUTPUT_TABLES.get(kind)
    if table is None:
        return None
    with owner_engine().connect() as c:
        row = c.execute(text(f"select o.company_id, t.id from {table} o join generation_runs r on r.id = o.run_id "
                             "join traces t on t.id = r.job_id where o.id = :i"), {"i": subject_id}).first()
    return (row[0], row[1]) if row else None


def append(company_id, trace_id, kind: str, name: str, *, refs: dict[str, Any] | None = None,
           **fields: Any) -> uuid.UUID:
    """Add a finished span to a trace that is not the one in progress (review happens later)."""
    from studio import secrets
    sid = uuid.uuid4()
    with tenant_session(company_id) as db:
        db.add(TraceSpan(id=sid, company_id=company_id, trace_id=trace_id, kind=kind, name=name[:300],
                         started_at=dt.datetime.now(dt.UTC), duration_ms=0, refs=secrets.redact(refs or {}),
                         **fields))
    return sid


def flag_producer(company_id, trace_id) -> int:
    """Flag the trace's generation span(s): the step that made the rejected or failing output."""
    with tenant_session(company_id) as db:
        return db.execute(text("update trace_spans set flag = true where trace_id = :t and kind = 'generation'"),
                          {"t": str(trace_id)}).rowcount


def on_verdict(p: dict[str, Any]) -> None:
    found = subject_trace(p["subject_kind"], p["subject_id"])
    if found is None:
        return
    company_id, trace_id = found
    name = p["verdict"] + (f": {p['reason']}" if p.get("reason") else "")
    append(company_id, trace_id, "human", name, refs={"verdict_id": p["verdict_id"], "verdict": p["verdict"],
                                                      "reason": p.get("reason"), "by_user_id": p.get("by_user_id")})
    if p["verdict"] == "rejected":
        flag_producer(company_id, trace_id)


def on_check(p: dict[str, Any]) -> None:
    found = subject_trace(p["kind"], p["id"])
    if found is None:
        return
    company_id, trace_id = found
    with owner_engine().connect() as c:
        row = c.execute(text("select score, passed, judge_model, job_id, error, rubric_key, rubric_version "
                             "from auto_checks where id = :i"), {"i": p["check_id"]}).mappings().first()
    row = dict(row or {})
    status = p.get("status")
    name = f"auto-check {row.get('rubric_key') or ''} v{row.get('rubric_version') or '?'}".strip()
    append(company_id, trace_id, "judge", name, model=row.get("judge_model"), error=row.get("error"),
           refs={"check_id": p["check_id"], "status": status, "passed": p.get("passed"),
                 "score": float(row["score"]) if row.get("score") is not None else None,
                 "judge_trace_id": str(row["job_id"]) if row.get("job_id") else None})
    if status == "done" and p.get("passed") is False:
        flag_producer(company_id, trace_id)


_installed = False


def install() -> None:
    """Subscribe to review's events (once per process: the API and the worker both call it)."""
    global _installed
    if _installed:
        return
    try:
        from studio.review import events
    except ImportError:
        return
    events.on("verdict_recorded", on_verdict)
    events.on("check_finished", on_check)
    _installed = True


def prompt_of(db, version_id) -> dict:
    """{"prompt_key", "prompt_version_label"} of the library or company prompt version that made an output,
    both None when there is none (or it is no longer known)."""
    none = {"prompt_key": None, "prompt_version_label": None}
    if version_id is None:
        return none
    from studio.learning.clusters import prompt_key_of
    from studio.prompts.resolve import version as resolve_version
    key = prompt_key_of(db, version_id)
    if key is None:
        return none
    try:
        return {"prompt_key": key, "prompt_version_label": resolve_version(db, key, version_id).label}
    except Exception:  # noqa: BLE001 - a version missing from the file or the database: show the key only
        return {"prompt_key": key, "prompt_version_label": None}
