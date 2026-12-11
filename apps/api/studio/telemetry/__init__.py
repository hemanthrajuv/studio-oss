# SPDX-License-Identifier: AGPL-3.0-or-later
"""Observability for self-hosters: OpenTelemetry traces and metrics, structured logs, error reports.

Nothing is sent anywhere unless the operator configures it:
  OTEL_EXPORTER_OTLP_ENDPOINT   traces and metrics over OTLP/HTTP (e.g. http://otel-lgtm:4318)
  SENTRY_DSN                    error reports to Sentry or GlitchTip
  STUDIO_LOG_FORMAT             json | console (json by default in prod), to stderr
See docs/self-hosting/observability.md.
"""
from __future__ import annotations

import threading
import uuid

from studio.telemetry import errors, jobs, logs, scrub, tracing  # noqa: F401

_lock = threading.Lock()
_instrumented: set[str] = set()
HEALTH_URLS = "api/health,api/ready"


def setup(app=None, *, service: str = "studio-api", configure_logs: bool = True) -> None:
    """Wire telemetry for this process: the API passes its FastAPI app, the worker passes none."""
    tracing.provider(service)
    jobs.meter_provider()
    if configure_logs:
        logs.configure()
    errors.setup(service)
    with _lock:
        if "libs" not in _instrumented:
            from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
            from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
            HTTPXClientInstrumentor().instrument(tracer_provider=tracing.provider())
            PsycopgInstrumentor().instrument(tracer_provider=tracing.provider(), skip_dep_check=True,
                                             enable_commenter=False)
            _instrumented.add("libs")
    if app is not None and id(app) not in _instrumented:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app, tracer_provider=tracing.provider(), excluded_urls=HEALTH_URLS,
                                           http_capture_headers_server_request=[],
                                           http_capture_headers_server_response=[])
        app.middleware("http")(_request_ids)
        _instrumented.add(id(app))


def instrument_engine(engine) -> None:
    """SQLAlchemy spans for one engine (studio.db calls this for each engine it makes)."""
    # EngineTracer directly: the instrumentor's instrument() also patches the async engine factory, which
    # needs greenlet (Studio uses no async engines)
    from opentelemetry.instrumentation.sqlalchemy.engine import EngineTracer
    from opentelemetry.semconv._incubating.metrics.db_metrics import create_db_client_connection_count
    EngineTracer(tracing.tracer("opentelemetry.instrumentation.sqlalchemy"), engine,
                 create_db_client_connection_count(jobs.meter_provider().get_meter("studio.db")),
                 enable_commenter=False)


async def _request_ids(request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    rid = rid[:64] if rid.replace("-", "").isalnum() else uuid.uuid4().hex
    token = logs.request_id.set(rid)
    if errors._enabled:  # Sentry reports from outside the span; tag its request scope with the trace id
        import sentry_sdk
        if tid := logs.current_trace_id():
            sentry_sdk.get_isolation_scope().set_tag("trace_id", tid)
    try:
        response = await call_next(request)
    finally:
        logs.request_id.reset(token)
    response.headers["X-Request-ID"] = rid
    return response
