# SPDX-License-Identifier: AGPL-3.0-or-later
"""The registry of secrets Studio holds at run time, and the credential patterns it recognises.

Used by the model gateway's refusal (`scan`, a prompt holding a secret is never sent) and by redaction
(`redact`, applied to traces, agent audit rows, job events, error responses and log records).

Three sources of secret values:
- loaded at start (`load_startup`): STUDIO_SECRET_KEY, the Anthropic key, database and storage passwords,
  and any environment variable whose name ends in _KEY, _SECRET, _TOKEN or _PASSWORD;
- added at use (`add`): e.g. a workspace provider key when it is saved or decrypted (generation-core's
  credentials module remembers those; this registry reads them too);
- the current request (`request_values`): the session cookie and bearer token of the request being served,
  set by `RequestSecretsMiddleware` and gone when the request ends.

Redaction never puts the value anywhere: a match becomes `[REDACTED:<kind>]`; a refusal names the kind only.
"""
from __future__ import annotations

import contextvars
import os
import re
import threading
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

MIN_VALUE = 8  # shorter values would redact ordinary words

# Credential patterns, most specific first. A pattern with a group redacts only the group.
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----(?:.*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----)?",
                               re.S)),
    ("studio_token", re.compile(r"\bstu_[A-Za-z0-9_\-]{16,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    # key|secret|password|token = <12+ chars with a digit>; the digit keeps "password: swordfish" in a
    # screenplay from counting as a credential.
    ("assignment", re.compile(
        r"(?i)\b(?:api[_\-]?key|secret(?:[_\-]?key)?|password|passwd|token|access[_\-]?key|client[_\-]?secret)"
        r"[\"']?\s*[:=]\s*[\"']?((?=[A-Za-z0-9_\-+/=.]*\d)[A-Za-z0-9_\-+/=.]{12,})")),
)

SECRET_KEY_NAMES = re.compile(r"(?i)(password|passwd|secret|api[_\-]?key|token|authorization|cookie|credential)")
_ID_KEY = re.compile(r"(?i)(_ids?|_kind|_count|tokens)$")  # token_id, max_tokens: names, not secrets
_ENV_SUFFIXES = ("_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_PASS")

_values: dict[str, str] = {}
_lock = threading.Lock()
_request: contextvars.ContextVar[tuple[tuple[str, str], ...]] = contextvars.ContextVar("studio_request_secrets",
                                                                                         default=())
_started = False


def add(value: str | None, kind: str = "secret") -> None:
    """Treat `value` as a secret from now on (redacted everywhere, refused in prompts)."""
    if value and len(value) >= MIN_VALUE:
        with _lock:
            _values[value] = kind


def forget(value: str) -> None:
    """For tests: stop treating a value as a secret."""
    with _lock:
        _values.pop(value, None)


def request_values(pairs: Iterable[tuple[str, str]]) -> contextvars.Token:
    """Secrets of the current request (session cookie, bearer token); returns a token for reset."""
    return _request.set(tuple((v, k) for v, k in pairs if v and len(v) >= MIN_VALUE))


def reset_request(token: contextvars.Token) -> None:
    _request.reset(token)


def _url_password(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return urlsplit(url.replace("+psycopg", "")).password
    except ValueError:
        return None


def load_startup(force: bool = False) -> None:
    """Load the secrets the process holds from its settings and environment (once)."""
    global _started
    if _started and not force:
        return
    _started = True
    from studio.secrets import logs
    logs.install()
    from studio.config import get_settings
    s = get_settings()
    add(s.secret_key, "signing_key")
    add(s.anthropic_api_key, "provider_key")
    add(s.app_db_password, "database")
    for url in (s.database_url, s.test_database_url, s.app_database_url):
        add(_url_password(url), "database")
    with _lock:
        named = set(_values)
    for name, value in os.environ.items():  # the settings above already named some of these (Docker: env only)
        if name.upper().endswith(_ENV_SUFFIXES) and _looks_random(value) and value not in named:
            add(value, "env_secret")


def _looks_random(value: str | None) -> bool:
    """An environment value worth treating as a secret: long, with letters and digits (so a setting like
    STUDIO_SOME_KEY=development never makes every prompt mentioning "development" a refusal)."""
    return bool(value) and len(value) >= 16 and any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def _external() -> list[tuple[str, str]]:
    """Provider keys generation-core's credentials module has seen (saved or decrypted)."""
    try:
        from studio.generation.providers import credentials
    except Exception:  # noqa: BLE001 - generation-core absent: nothing to add
        return []
    with credentials._known_lock:
        return [(v, "provider_key") for v in credentials._known if len(v) >= MIN_VALUE]


def known_values() -> list[tuple[str, str]]:
    """Every known secret value with its kind, longest first (so a longer secret wins over a prefix)."""
    load_startup()
    with _lock:
        pairs = list(_values.items())
    pairs += _external() + list(_request.get())
    return sorted(set(pairs), key=lambda p: len(p[0]), reverse=True)


def scan(text: str) -> str | None:
    """The kind of the first secret found in `text` (a known value or a credential pattern), else None."""
    if not text:
        return None
    for value, kind in known_values():
        if value in text:
            return kind
    for kind, rx in PATTERNS:
        if rx.search(text):
            return kind
    return None


def redact_text(text: str) -> str:
    if not text:
        return text
    for value, kind in known_values():
        if value in text:
            text = text.replace(value, f"[REDACTED:{kind}]")
    for kind, rx in PATTERNS:
        if rx.groups:
            text = rx.sub(lambda m, k=kind: m.group(0).replace(m.group(1), f"[REDACTED:{k}]"), text)
        else:
            text = rx.sub(f"[REDACTED:{kind}]", text)
    return text


def redact(obj: Any, _key: str | None = None) -> Any:
    """A copy of `obj` with secrets replaced: strings by value and pattern, and any string under a
    secret-like key name (password, token, api_key, authorization, cookie, ...) entirely."""
    if isinstance(obj, str):
        if _key is not None and SECRET_KEY_NAMES.search(_key) and not _ID_KEY.search(_key) and obj:
            return "[REDACTED:by_name]"
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: redact(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        out = [redact(v, _key) for v in obj]
        return out if isinstance(obj, list) else tuple(out)
    return obj
