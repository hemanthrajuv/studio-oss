# SPDX-License-Identifier: AGPL-3.0-or-later
"""Traces: one TracerProvider per process. Spans always exist (log lines and jobs carry their ids), but
they are exported only when OTEL_EXPORTER_OTLP_ENDPOINT (or ..._TRACES_ENDPOINT) is set; with neither,
nothing leaves the process. Every exported span passes the deny list first (scrub.py)."""
from __future__ import annotations

import os
import threading
from collections.abc import Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.trace import Status
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter, SpanExportResult

from studio.telemetry import scrub

_lock = threading.Lock()
_provider: TracerProvider | None = None


def otlp_configured() -> bool:
    return bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))


class ScrubbingExporter(SpanExporter):
    """Hands the wrapped exporter copies of the spans with the deny list applied."""

    def __init__(self, inner: SpanExporter):
        self.inner = inner

    @staticmethod
    def clean(span: ReadableSpan) -> ReadableSpan:
        events = [type(e)(e.name, scrub.clean_attributes(e.attributes), e.timestamp) for e in span.events]
        status = span.status
        if status.description:  # error text can quote tokens or emails, like any attribute
            status = Status(status.status_code, scrub.redact_text(status.description))
        return ReadableSpan(
            name=span.name, context=span.context, parent=span.parent, resource=span.resource,
            attributes=scrub.clean_attributes(span.attributes), events=events, links=span.links, kind=span.kind,
            status=status, start_time=span.start_time, end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self.inner.export([self.clean(s) for s in spans])

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.inner.force_flush(timeout_millis)


def provider(service: str = "studio-api") -> TracerProvider:
    """The process's TracerProvider, created (and made global) on first use."""
    global _provider
    with _lock:
        if _provider is None:
            from studio import __version__
            res = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", service),
                                   "service.version": __version__})
            _provider = TracerProvider(resource=res)
            if otlp_configured():
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                _provider.add_span_processor(BatchSpanProcessor(ScrubbingExporter(OTLPSpanExporter())))
            trace.set_tracer_provider(_provider)
        return _provider


def add_exporter(exporter: SpanExporter, *, batch: bool = False) -> None:
    """Export to another destination too (tests use an in-memory exporter); always scrubbed."""
    p = provider()
    wrapped = ScrubbingExporter(exporter)
    p.add_span_processor(BatchSpanProcessor(wrapped) if batch else SimpleSpanProcessor(wrapped))


def tracer(name: str = "studio"):
    return provider().get_tracer(name)
