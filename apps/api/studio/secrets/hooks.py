# SPDX-License-Identifier: AGPL-3.0-or-later
"""Redaction on write for the records agents leave behind, whoever writes them through the ORM.

Trace spans (input and output excerpts, error, refs), traces (title), model call errors, job events and job
errors are redacted in a `before_insert` / `before_update` listener, so the tracer (learning-loop) and any
later writer inherit redaction without remembering to call it. Raw SQL writers call `secrets.redact`
themselves (the job queue does; agent_calls go through `studio.agent.audit`).
"""
from __future__ import annotations

from sqlalchemy import event

from studio.secrets.registry import redact, redact_text

FIELDS: dict[str, tuple[str, ...]] = {
    "trace_spans": ("input_excerpt", "output_excerpt", "error", "refs", "name"),
    "traces": ("title",),
    "model_calls": ("error",),
    "job_events": ("payload",),
    "jobs": ("error",),
    "agent_calls": ("args", "reason"),
}
_installed = False


def _clean(mapper, connection, target) -> None:
    for name in FIELDS.get(mapper.local_table.name, ()):
        value = getattr(target, name, None)
        if isinstance(value, str):
            setattr(target, name, redact_text(value))
        elif isinstance(value, (dict, list)):
            setattr(target, name, redact(value))


def install() -> None:
    """Attach the listeners to every mapped class whose table is in FIELDS (once)."""
    global _installed
    if _installed:
        return
    _installed = True
    from studio.db.models import Base
    import studio.learning.models  # noqa: F401  (map traces and spans)
    import studio.agent.models  # noqa: F401
    for m in Base.registry.mappers:
        if m.local_table is not None and m.local_table.name in FIELDS:
            event.listen(m.class_, "before_insert", _clean)
            event.listen(m.class_, "before_update", _clean)
