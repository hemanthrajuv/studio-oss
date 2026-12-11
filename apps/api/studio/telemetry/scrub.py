# SPDX-License-Identifier: AGPL-3.0-or-later
"""What never leaves the process in telemetry: one deny list for span attributes, log fields and error reports.

- keys naming a secret or personal detail (password, token, cookie, authorization, email, ...) lose their value;
- HTTP header attributes are dropped whole; URLs lose their query string and token-like path segments
  (invitation, share and reset links carry their token in the path);
- any text value is cleaned of bearer tokens, Studio API tokens (`stu_...`), vendor keys (`sk-...`), email
  addresses and every secret the app has decrypted (generation.providers.credentials).
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[redacted]"
DENY_KEY = re.compile(r"pass(word|wd)?|secret|token|cookie|authori[sz]ation|api[_-]?key|session|csrf|e-?mail|"
                      r"credential|private[_-]?key|dsn", re.I)
DROP_PREFIXES = ("http.request.header.", "http.response.header.")
URL_KEYS = {"http.url", "url.full", "http.target", "url.path", "url.query", "http.request.uri"}
# keys that only name things, never hold them (OTel semantic conventions)
SAFE_KEYS = {"http.route", "db.system", "db.name", "db.operation", "rpc.method"}

_PATTERNS = [
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer " + REDACTED),
    (re.compile(r"\bstu_[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b"), REDACTED),
]
_TOKENISH = re.compile(r"^[A-Za-z0-9_-]{20,}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def redact_text(text: str) -> str:
    for rx, repl in _PATTERNS:
        text = rx.sub(repl, text)
    try:
        from studio.generation.providers import credentials
        text = credentials.redact(text)
    except Exception:  # noqa: BLE001 - redaction must never break logging
        pass
    return text


def clean_url(url: str) -> str:
    base = url.split("?", 1)[0].split("#", 1)[0]
    parts = [REDACTED if (_TOKENISH.match(p) and not _UUID.match(p)) else p for p in base.split("/")]
    return redact_text("/".join(parts))


def denied(key: str) -> bool:
    return key not in SAFE_KEYS and bool(DENY_KEY.search(key))


def clean_value(key: str, value: Any) -> Any:
    if denied(key):
        return REDACTED
    if isinstance(value, str):
        return clean_url(value) if key in URL_KEYS else redact_text(value)
    if isinstance(value, (list, tuple)):
        return type(value)(redact_text(v) if isinstance(v, str) else v for v in value)
    return value


def clean_attributes(attrs: Mapping[str, Any] | None) -> dict[str, Any]:
    return {k: clean_value(k, v) for k, v in (attrs or {}).items() if not k.startswith(DROP_PREFIXES)}


def clean_mapping(data: Any, depth: int = 0) -> Any:
    """Recursively clean a JSON-like structure (log events, error reports)."""
    if depth > 8:
        return data
    if isinstance(data, Mapping):
        return {k: (REDACTED if isinstance(k, str) and denied(k) else clean_mapping(v, depth + 1))
                for k, v in data.items()}
    if isinstance(data, list):
        return [clean_mapping(v, depth + 1) for v in data]
    if isinstance(data, str):
        return redact_text(data)
    return data
