# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run traces: one trace per claimed job, spans for each step, model call, generation, judge and person.

    with tracer.job_trace(job):                      # the worker, around the handler
        with tracer.span("step", "write scene") as sp:
            sp.set(refs={"scene_id": ...})
            gateway.complete(...)                    # adds an `llm` span under it (tracer.record)

A job's trace has the job's id (so a job id names its trace). The trace in progress is context-local (a ContextVar), so code that runs inside a job adds spans without
passing anything around; outside a job, `span()` and `record()` do nothing. Rows are written through the ORM
in their own short transactions, so agent-security's redaction listeners apply, and the tracer also drops any
value under a secret-like key itself. Excerpts are capped at 8 KB; the full text goes to the object store
(`traces/<company>/<trace>/<span>-in|out.txt`, key in `refs`) and, for a project trace, an asset row named by
`payload_asset_id`. The tracer never fails the work it records: a write error is logged and dropped.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import datetime as dt
import hashlib
import logging
import time
import uuid
from decimal import Decimal
from typing import Any, Iterator

from sqlalchemy import func, select, update

from studio import secrets
from studio.db import tenant_session
from studio.learning.models import Trace, TraceSpan

log = logging.getLogger("studio.traces")
EXCERPT_BYTES = 8 * 1024
KINDS = ("llm", "generation", "judge", "human", "step")


@dataclasses.dataclass
class _Ctx:
    trace_id: uuid.UUID
    company_id: uuid.UUID
    project_id: uuid.UUID | None
    stack: list[uuid.UUID]


_current: contextvars.ContextVar[_Ctx | None] = contextvars.ContextVar("studio_trace", default=None)


def current_trace_id() -> uuid.UUID | None:
    c = _current.get()
    return c.trace_id if c else None


def current_span_id() -> uuid.UUID | None:
    c = _current.get()
    return c.stack[-1] if c and c.stack else None


def _cap(text: str | None) -> tuple[str | None, bool]:
    if text is None:
        return None, False
    raw = text.encode("utf-8")
    if len(raw) <= EXCERPT_BYTES:
        return text, False
    return raw[:EXCERPT_BYTES].decode("utf-8", "ignore") + "…", True


class Span:
    """A span being recorded; `set()` adds fields, `excerpt()` the input or output text."""

    def __init__(self, ctx: _Ctx | None, kind: str, name: str):
        self.ctx, self.kind, self.name = ctx, kind, name
        self.id = uuid.uuid4()
        self.fields: dict[str, Any] = {}
        self.refs: dict[str, Any] = {}
        self._payloads: dict[str, str] = {}

    def set(self, *, refs: dict[str, Any] | None = None, **fields: Any) -> "Span":
        if refs:
            self.refs.update(refs)
        self.fields.update(fields)
        return self

    def excerpt(self, *, input: str | None = None, output: str | None = None) -> "Span":
        for side, text in (("in", input), ("out", output)):
            if text is None:
                continue
            capped, cut = _cap(secrets.redact_text(text))
            self.fields["input_excerpt" if side == "in" else "output_excerpt"] = capped
            if cut:
                self._payloads[side] = secrets.redact_text(text)
        return self


def _store_payloads(ctx: _Ctx, sp: Span, db) -> None:
    if not sp._payloads:
        return
    from studio.db.models import Asset
    from studio.media.store import get_store
    store = get_store()
    for side in ("in", "out"):
        if side not in sp._payloads:
            continue
        data = sp._payloads[side].encode("utf-8")
        key = f"traces/{ctx.company_id}/{ctx.trace_id}/{sp.id}-{side}.txt"
        store.put(key, data, "text/plain")
        sp.refs[f"payload_{side}"] = key
        if ctx.project_id is not None and "payload_asset_id" not in sp.fields:  # the first (input) payload
            aid = uuid.uuid4()
            db.add(Asset(id=aid, company_id=ctx.company_id, project_id=ctx.project_id, key=key,
                         filename=f"trace-{sp.id}-{side}.txt", content_type="text/plain", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest()))
            db.flush()
            sp.fields["payload_asset_id"] = aid


def _insert(ctx: _Ctx, sp: Span, started: dt.datetime, parent: uuid.UUID | None) -> bool:
    """Write the span's row when it opens, so spans nested under it can point at it."""
    try:
        with tenant_session(ctx.company_id) as db:
            db.add(TraceSpan(id=sp.id, company_id=ctx.company_id, trace_id=ctx.trace_id, parent_id=parent,
                             kind=sp.kind, name=sp.name[:300], started_at=started))
        return True
    except Exception as e:  # noqa: BLE001 - tracing never breaks the work
        log.warning("trace span not written: %s", str(e).splitlines()[0][:300])
        return False


def _finish(ctx: _Ctx, sp: Span, duration_ms: int | None, error: str | None) -> None:
    """Fill in the span's fields when it closes (through the ORM, so redaction listeners apply)."""
    try:
        with tenant_session(ctx.company_id) as db:
            row = db.get(TraceSpan, sp.id)
            if row is None:
                return
            _store_payloads(ctx, sp, db)
            fields = {k: v for k, v in sp.fields.items() if k in _COLUMNS}
            if fields.get("cost_usd") is not None:
                fields["cost_usd"] = Decimal(str(fields["cost_usd"]))
            error = error or fields.pop("error", None)
            fields.pop("error", None)
            for k, v in fields.items():
                setattr(row, k, v)
            row.refs = secrets.redact(sp.refs)
            row.duration_ms, row.error = duration_ms, error
    except Exception as e:  # noqa: BLE001
        log.warning("trace span not finished: %s", str(e).splitlines()[0][:300])


def _write(ctx: _Ctx, sp: Span, started: dt.datetime, duration_ms: int | None, parent: uuid.UUID | None,
           error: str | None) -> None:
    if _insert(ctx, sp, started, parent):
        _finish(ctx, sp, duration_ms, error)


_COLUMNS = {"model", "prompt_version_id", "tokens_in", "tokens_out", "cost_usd", "input_excerpt",
            "output_excerpt", "payload_asset_id", "error", "flag"}


@contextlib.contextmanager
def span(kind: str, name: str, **fields: Any) -> Iterator[Span]:
    """Record a span around the block (nested under the open one). A no-op outside a trace."""
    if kind not in KINDS:
        raise ValueError(f"span kind {kind!r} is not one of {KINDS}")
    ctx = _current.get()
    sp = Span(ctx, kind, name).set(**fields)
    if ctx is None:
        yield sp
        return
    parent = ctx.stack[-1] if ctx.stack else None
    started, t0 = dt.datetime.now(dt.UTC), time.monotonic()
    written = _insert(ctx, sp, started, parent)
    ctx.stack.append(sp.id) if written else None
    error = None
    try:
        yield sp
    except BaseException as e:
        error = f"{type(e).__name__}: {e}"[:2000]
        raise
    finally:
        if written:
            ctx.stack.pop()
            _finish(ctx, sp, int((time.monotonic() - t0) * 1000), error)


def record(kind: str, name: str, *, started: dt.datetime, duration_ms: int, input: str | None = None,
           output: str | None = None, error: str | None = None, refs: dict | None = None, **fields: Any) -> None:
    """Add a finished span (e.g. the gateway's `llm` span) under the open one. A no-op outside a trace."""
    ctx = _current.get()
    if ctx is None:
        return
    sp = Span(ctx, kind, name).set(refs=refs, **fields).excerpt(input=input, output=output)
    _write(ctx, sp, started, duration_ms, ctx.stack[-1] if ctx.stack else None, error)


def _open(job) -> _Ctx | None:
    try:
        with tenant_session(job.company_id) as db:
            tr = db.scalars(select(Trace).where(Trace.job_id == job.id)).first()
            if tr is None:
                tr = Trace(id=job.id, company_id=job.company_id, project_id=job.project_id, job_id=job.id, kind=job.kind,
                           title=job.kind, status="running")
                db.add(tr)
            else:  # a retried attempt adds to the same trace
                tr.status, tr.ended_at, tr.duration_ms = "running", None, None
            db.flush()
            return _Ctx(tr.id, job.company_id, job.project_id, [])
    except Exception as e:  # noqa: BLE001
        log.warning("trace not opened for job %s: %s", job.id, str(e).splitlines()[0][:300])
        return None


def _close(ctx: _Ctx, status: str) -> None:
    try:
        with tenant_session(ctx.company_id) as db:
            tr = db.get(Trace, ctx.trace_id)
            tr.cost_usd = db.scalar(select(func.sum(TraceSpan.cost_usd)).where(TraceSpan.trace_id == ctx.trace_id))
            tr.status, tr.ended_at = status, dt.datetime.now(dt.UTC)
            tr.duration_ms = int((tr.ended_at - tr.started_at).total_seconds() * 1000)
    except Exception as e:  # noqa: BLE001
        log.warning("trace not closed: %s", str(e).splitlines()[0][:300])


@contextlib.contextmanager
def job_trace(job) -> Iterator[_Ctx | None]:
    """The worker's wrapper: open (or reopen) the job's trace, run the handler under an attempt span, close it
    with the outcome. A `Cancelled` exception closes it as cancelled."""
    ctx = _open(job)
    if ctx is None:
        yield None
        return
    token = _current.set(ctx)
    status = "done"
    try:
        with span("step", f"{job.kind} (attempt {getattr(job, 'attempt', 1)})"):
            yield ctx
    except BaseException as e:
        status = "cancelled" if type(e).__name__ == "Cancelled" else "failed"
        raise
    finally:
        _current.reset(token)
        _close(ctx, status)


def flag(span_id: uuid.UUID | str, company_id: uuid.UUID | str) -> None:
    """Mark a span as the one that produced a rejected or failed output."""
    with tenant_session(company_id) as db:
        db.execute(update(TraceSpan).where(TraceSpan.id == uuid.UUID(str(span_id))).values(flag=True))
