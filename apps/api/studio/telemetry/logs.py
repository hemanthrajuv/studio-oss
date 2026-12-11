# SPDX-License-Identifier: AGPL-3.0-or-later
"""Structured logs. Every line, from structlog or the standard `logging` module, carries the trace and span
ids of the current span, the request id (API) or job id (worker), and passes the redaction processor.

STUDIO_LOG_FORMAT=json (the default when STUDIO_ENV=prod) writes one JSON object per line; `console` writes
readable lines for development. STUDIO_LOG_LEVEL sets the level (default INFO).
"""
from __future__ import annotations

import contextvars
import logging
import os
import sys

import structlog
from opentelemetry import trace

from studio.telemetry import scrub

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("studio_request_id", default=None)
job_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("studio_job_id", default=None)
# the job attempt's trace id, kept after its span ends so the worker's own failure line still carries it
job_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("studio_job_trace_id", default=None)


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else job_trace_id.get()


def add_ids(_logger, _method, event: dict) -> dict:
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event.setdefault("trace_id", format(ctx.trace_id, "032x"))
        event.setdefault("span_id", format(ctx.span_id, "016x"))
    elif (tid := job_trace_id.get()) is not None:
        event.setdefault("trace_id", tid)
    if (rid := request_id.get()) is not None:
        event.setdefault("request_id", rid)
    if (jid := job_id.get()) is not None:
        event.setdefault("job_id", jid)
    return event


def redact(_logger, _method, event: dict) -> dict:
    return scrub.clean_mapping(event)


def _format() -> str:
    default = "json" if os.environ.get("STUDIO_ENV", "dev") == "prod" else "console"
    return os.environ.get("STUDIO_LOG_FORMAT", default).lower()


def configure(fmt: str | None = None, *, stream=None, level: str | None = None) -> None:
    """Route structlog and stdlib logging through one pipeline (idempotent; call again to change it)."""
    fmt = (fmt or _format()).lower()
    shared = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        add_ids,
    ]
    renderer = (structlog.processors.JSONRenderer() if fmt == "json"
                else structlog.dev.ConsoleRenderer(colors=False))
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                    structlog.processors.format_exc_info, redact, renderer],
    )
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(formatter)
    handler._studio = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_studio", False):
            root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel((level or os.environ.get("STUDIO_LOG_LEVEL", "INFO")).upper())


def get(name: str | None = None):
    return structlog.get_logger(name)


def reset() -> None:
    """Remove the handler configure() added (tests)."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_studio", False):
            root.removeHandler(h)
