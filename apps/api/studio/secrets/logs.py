# SPDX-License-Identifier: AGPL-3.0-or-later
"""Log redaction: every log record's message (and traceback) is redacted when the record is created.

A record factory rather than a filter on the root logger: filters on a logger do not see records that
propagate up from child loggers, while the factory sees every record any logger creates.
"""
from __future__ import annotations

import logging

_installed = False


class RedactingFilter(logging.Filter):
    """For handlers that want it explicitly; the factory below already covers every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        _clean(record)
        return True


def _clean(record: logging.LogRecord) -> None:
    from studio.secrets.registry import redact_text
    try:
        msg = record.getMessage()
    except Exception:  # noqa: BLE001 - a malformed record is logged as it is
        return
    clean = redact_text(msg)
    if clean != msg:
        record.msg, record.args = clean, None
    if record.exc_info and record.exc_info[1] is not None:
        record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
        record.exc_info = None


def install() -> None:
    """Wrap the log record factory (once) and add the filter to the root logger's handlers."""
    global _installed
    if _installed:
        return
    _installed = True
    base = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = base(*args, **kwargs)
        _clean(record)
        return record

    logging.setLogRecordFactory(factory)
    for h in logging.getLogger().handlers:
        h.addFilter(RedactingFilter())
