# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jobs in traces and metrics.

- enqueue stores the current trace context in the job's input as `_trace` ({"traceparent": ...}), so the
  worker's span for the job is a child of the request that queued it, even across processes and retries;
- each job attempt runs in a span `job <kind>` with job id, kind, pool and attempt; a failure records the
  error and marks the span failed;
- metrics: `studio.jobs.finished` (count) and `studio.jobs.duration` (seconds) by kind, pool and outcome,
  and, from workers, `studio.queue.depth` and `studio.queue.oldest_wait` by pool and kind.
Metrics are exported only when OTLP is configured (OTEL_EXPORTER_OTLP_ENDPOINT or ..._METRICS_ENDPOINT).
"""
from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Iterator
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.trace import Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from studio.telemetry import tracing

TRACE_KEY = "_trace"
_prop = TraceContextTextMapPropagator()
_lock = threading.Lock()
_meters: dict[str, Any] = {}


# --- trace context in job input ------------------------------------------------------------------------------

def inject(job_input: dict | None) -> dict:
    """The input with the current trace context added (unchanged when there is no current span)."""
    carrier: dict[str, str] = {}
    _prop.inject(carrier)
    out = dict(job_input or {})
    out.pop(TRACE_KEY, None)  # only the server sets it; a caller cannot attach a job to another trace
    if carrier.get("traceparent"):
        out[TRACE_KEY] = carrier
    return out


@contextlib.contextmanager
def job_span(job) -> Iterator[trace.Span]:
    """Run a job attempt inside a span whose parent is the request that enqueued it."""
    carrier = (job.input or {}).get(TRACE_KEY) if isinstance(job.input, dict) else None
    parent = _prop.extract(carrier) if carrier else otel_context.Context()
    attrs = {"job.id": str(job.id), "job.kind": job.kind, "job.pool": job.pool, "job.attempt": job.attempt}
    started, outcome = time.monotonic(), "succeeded"
    span = tracing.tracer("studio.jobs").start_span(f"job {job.kind}", context=parent,
                                                     kind=trace.SpanKind.CONSUMER, attributes=attrs)
    token = otel_context.attach(trace.set_span_in_context(span))
    from studio.telemetry import logs
    logs.job_trace_id.set(format(span.get_span_context().trace_id, "032x"))  # the worker clears it
    try:
        yield span
    except BaseException as e:
        from studio.jobs.context import Cancelled
        outcome = "cancelled" if isinstance(e, Cancelled) else "failed"
        if outcome == "failed":
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, f"{type(e).__name__}: {e}"))
        raise
    finally:
        otel_context.detach(token)
        span.set_attribute("job.outcome", outcome)
        span.end()
        record_finished(job.kind, job.pool, outcome, time.monotonic() - started)


# --- metrics ---------------------------------------------------------------------------------------------------

def metrics_configured() -> bool:
    return bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"))


def meter_provider(readers: list[MetricReader] | None = None, *, reset: bool = False) -> MeterProvider:
    """This process's MeterProvider. `readers` (tests) replaces it with one that reads into them."""
    with _lock:
        if reset or readers is not None or "provider" not in _meters:
            rs = list(readers or [])
            if readers is None and metrics_configured():
                from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
                rs.append(PeriodicExportingMetricReader(OTLPMetricExporter()))
            old = _meters.get("provider")
            _meters.clear()
            _meters["provider"] = MeterProvider(metric_readers=rs, resource=tracing.provider().resource)
            if old is not None:
                old.shutdown()
            m = _meters["provider"].get_meter("studio.jobs")
            _meters["finished"] = m.create_counter("studio.jobs.finished", unit="1",
                                                   description="Job attempts that ended, by outcome")
            _meters["duration"] = m.create_histogram("studio.jobs.duration", unit="s",
                                                     description="Time a job attempt ran")
        return _meters["provider"]


def record_finished(kind: str, pool: str, outcome: str, seconds: float) -> None:
    meter_provider()
    labels = {"job.kind": kind, "job.pool": pool, "job.outcome": outcome}
    _meters["finished"].add(1, labels)
    _meters["duration"].record(seconds, labels)


def _queue_rows() -> list[tuple[str, str, int, float]]:
    from sqlalchemy import text

    from studio.db import owner_engine
    with owner_engine().connect() as c:
        return [tuple(r) for r in c.execute(text(
            "select pool, kind, count(*), coalesce(extract(epoch from now() - min(created_at)), 0) "
            "from jobs where state = 'queued' and run_after <= now() group by pool, kind"))]


def _observe(index: int):
    def cb(options: CallbackOptions):
        try:
            rows = _queue_rows()
        except Exception:  # noqa: BLE001 - database down: report nothing this round
            return []
        return [Observation(r[index], {"job.pool": r[0], "job.kind": r[1]}) for r in rows]
    return cb


def register_queue_gauges() -> None:
    """Queue depth and oldest wait, read from the database at each export (workers call this once)."""
    meter_provider()
    if _meters.get("gauges"):
        return
    m = _meters["provider"].get_meter("studio.jobs")
    m.create_observable_gauge("studio.queue.depth", [_observe(2)], unit="1",
                              description="Jobs waiting to run, by pool and kind")
    m.create_observable_gauge("studio.queue.oldest_wait", [_observe(3)], unit="s",
                              description="How long the oldest waiting job has waited")
    _meters["gauges"] = True
