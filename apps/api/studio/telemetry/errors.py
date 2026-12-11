# SPDX-License-Identifier: AGPL-3.0-or-later
"""Error reports over the Sentry protocol (Sentry or a self-hosted GlitchTip), only when SENTRY_DSN is set.

Reports carry the release (Studio's version), the environment and the current trace id, so a report links
to its trace. `before_send` removes request bodies, cookies, query strings and every header but a few
harmless ones, drops user details, and runs the deny list over what remains. No performance tracing or
profiling is sent from here: traces go through OpenTelemetry only.
"""
from __future__ import annotations

import os
from typing import Any

from opentelemetry import trace

from studio.telemetry import scrub

KEEP_HEADERS = {"user-agent", "content-type", "content-length", "accept", "host", "x-request-id"}
_enabled = False


def dsn() -> str | None:
    return os.environ.get("SENTRY_DSN") or None


def before_send(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    req = event.get("request")
    if isinstance(req, dict):
        req.pop("data", None)
        req.pop("cookies", None)
        req.pop("query_string", None)
        req.pop("env", None)
        if "url" in req and isinstance(req["url"], str):
            req["url"] = scrub.clean_url(req["url"])
        headers = req.get("headers") or {}
        req["headers"] = {k: v for k, v in headers.items() if k.lower() in KEEP_HEADERS}
    event.pop("user", None)
    from studio.telemetry import logs
    # the OpenTelemetry trace: the current span, else the job's, else the one the request middleware tagged
    tid = logs.current_trace_id() or (event.get("tags") or {}).get("trace_id")
    if tid:
        event.setdefault("tags", {})["trace_id"] = tid
        event.setdefault("contexts", {}).setdefault("trace", {})["trace_id"] = tid
    return scrub.clean_mapping(event)


def setup(service: str = "studio-api") -> bool:
    """Start error reporting when SENTRY_DSN is set; returns whether it is on."""
    global _enabled
    if _enabled or not dsn():
        return _enabled
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    from studio import __version__
    sentry_sdk.init(
        dsn=dsn(), release=f"studio@{__version__}",
        environment=os.environ.get("SENTRY_ENVIRONMENT") or os.environ.get("STUDIO_ENV", "dev"),
        server_name=service, send_default_pii=False, include_local_variables=False, max_request_body_size="never",
        traces_sample_rate=None, profiles_sample_rate=None, before_send=before_send,
        integrations=[LoggingIntegration(event_level=None)],  # exceptions only, not every error log line
        default_integrations=True)
    sentry_sdk.set_tag("service", service)
    _enabled = True
    return True


def capture(exc: BaseException) -> None:
    if _enabled:
        import sentry_sdk
        sentry_sdk.capture_exception(exc)
