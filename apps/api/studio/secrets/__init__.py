# SPDX-License-Identifier: AGPL-3.0-or-later
"""Secret hygiene: the registry of secret values and credential patterns, and redaction (agent-security).

    from studio import secrets
    secrets.scan(prompt)        # kind of the first secret found, or None
    secrets.redact(obj)         # copy with secrets replaced by [REDACTED:<kind>]
"""
from studio.secrets.registry import (PATTERNS, add, forget, known_values, load_startup, redact, redact_text,
                                     request_values, reset_request, scan)

__all__ = ["PATTERNS", "add", "forget", "known_values", "load_startup", "redact", "redact_text",
           "request_values", "reset_request", "scan"]
