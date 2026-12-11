# SPDX-License-Identifier: AGPL-3.0-or-later
"""Observability (open-source-release group 5): traces, job propagation and metrics, logs, error reports."""
from __future__ import annotations

import gzip
import http.server
import io
import json
import socket
import threading
import uuid

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from jobhelpers import claim_until, clear_queue, enqueue
from studio.jobs import registry as job_registry
from studio.jobs.worker import Worker
from studio.telemetry import errors, jobs, logs, scrub, tracing

_EXPORTER = InMemorySpanExporter()
_ADDED: list[bool] = []

FAIL_KIND = "test.telemetry_render_fail"


@job_registry.handler(FAIL_KIND, pool="render", max_attempts=1, api=True)
def _render_fails(ctx):
    import logging
    logging.getLogger("studio.render").warning("render failed using key stu_live0123456789abcdef")
    raise RuntimeError("encoder exploded")


@pytest.fixture
def spans():
    if not _ADDED:
        tracing.add_exporter(_EXPORTER)
        _ADDED.append(True)
    _EXPORTER.clear()
    yield _EXPORTER
    _EXPORTER.clear()


def _text(span_list) -> str:
    out = []
    for s in span_list:
        out.append(json.dumps({"name": s.name, "attrs": dict(s.attributes or {}),
                               "events": [dict(e.attributes or {}) for e in s.events]}, default=str))
    return "\n".join(out)


# --- 5.1 traces --------------------------------------------------------------------------------------------------


def test_no_exporter_unless_configured(monkeypatch, spans, person):
    """With no OTLP endpoint there is no OTLP exporter and requests open no connection except the database's."""
    assert not tracing.otlp_configured()
    procs = tracing.provider()._active_span_processor._span_processors
    exporters = [type(getattr(getattr(p, "span_exporter", None), "inner", None)).__name__ for p in procs]
    assert "OTLPSpanExporter" not in exporters

    from studio.config import get_settings
    from sqlalchemy.engine import make_url
    db = make_url(get_settings().app_url)
    allowed = {db.host, "localhost", "127.0.0.1", "::1"}
    attempts = []
    real = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in allowed:
            attempts.append(address)
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    assert person.client.get("/api/auth/me").status_code == 200
    assert spans.get_finished_spans(), "spans are made (for logs and jobs) even when nothing is exported"
    assert attempts == []


def test_sign_in_span_has_no_email_cookie_or_password(spans):
    from conftest import PASSWORD, Person

    p = Person(email=f"secret-{uuid.uuid4().hex[:8]}@example.com")
    assert p.signup().status_code == 201
    spans.clear()
    r = p.signin()
    assert r.status_code == 200
    cookie = next(iter(p.client.cookies.values()))
    found = spans.get_finished_spans()
    assert any("signin" in (s.attributes or {}).get("http.route", "") for s in found)
    text = _text(found)
    assert p.email not in text and PASSWORD not in text and cookie not in text
    assert "http.request.header" not in text


def test_span_status_and_exception_text_are_redacted(spans):
    try:
        with tracing.tracer("t").start_as_current_span("boom"):
            raise RuntimeError("vendor refused key stu_abcdefghijklmnopqrs for a@b.example")
    except RuntimeError:
        pass
    s = next(x for x in spans.get_finished_spans() if x.name == "boom")
    text = (s.status.description or "") + _text([s])
    assert "stu_abcdefghijklmnopqrs" not in text and "a@b.example" not in text and "redacted" in text


def test_deny_list_cleans_attributes():
    out = scrub.clean_attributes({
        "user.email": "a@b.example", "http.request.header.cookie": ["s=1"], "enduser.token": "x",
        "http.url": "https://h/api/invitations/by-token/AbCdEfGhIjKlMnOpQrStUvWxYz012345?next=/x",
        "db.statement": "select 1 -- stu_abcdefghijklmnop", "http.route": "/api/auth/signin"})
    assert out["user.email"] == scrub.REDACTED and out["enduser.token"] == scrub.REDACTED
    assert "http.request.header.cookie" not in out
    assert out["http.url"] == "https://h/api/invitations/by-token/[redacted]"
    assert "stu_abcdefghijklmnop" not in out["db.statement"] and out["http.route"] == "/api/auth/signin"


# --- 5.2 job propagation and metrics -------------------------------------------------------------------------


def test_failing_render_job_shares_the_requests_trace(spans, person):
    clear_queue()
    project = person.project()
    r = person.client.post(f"/api/projects/{project['id']}/jobs", json={"kind": FAIL_KIND, "input": {
        "_trace": {"traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01"}}})  # a client cannot pick the trace
    assert r.status_code == 201, r.text
    job_id = uuid.UUID(r.json()["id"])
    request_span = next(s for s in spans.get_finished_spans()
                        if s.kind.name == "SERVER" and "jobs" in (s.attributes or {}).get("http.route", ""))
    Worker(["render"]).run(claim_until("render", job_id))
    job_span = next(s for s in spans.get_finished_spans() if s.name == f"job {FAIL_KIND}")
    assert job_span.context.trace_id == request_span.context.trace_id
    assert job_span.context.trace_id != int("1" * 32, 16)
    assert job_span.status.status_code.name == "ERROR"
    assert job_span.attributes["job.pool"] == "render" and job_span.attributes["job.outcome"] == "failed"


def _depth(reader, kind) -> float:
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                if m.name == "studio.queue.depth":
                    return sum(p.value for p in m.data.data_points if p.attributes.get("job.kind") == kind)
    return 0


def test_queue_depth_rises_when_render_jobs_wait(person):
    reader = InMemoryMetricReader()
    jobs.meter_provider(readers=[reader])
    jobs.register_queue_gauges()
    try:
        clear_queue()
        assert _depth(reader, FAIL_KIND) == 0
        for _ in range(3):
            enqueue(person, FAIL_KIND)
        assert _depth(reader, FAIL_KIND) == 3
    finally:
        clear_queue()
        jobs.meter_provider(reset=True)


def test_job_outcomes_are_counted(person):
    reader = InMemoryMetricReader()
    jobs.meter_provider(readers=[reader])
    try:
        clear_queue()
        job_id = enqueue(person, FAIL_KIND)
        Worker(["render"]).run(claim_until("render", job_id))
        names = {m.name: m for rm in reader.get_metrics_data().resource_metrics for sm in rm.scope_metrics
                 for m in sm.metrics}
        point = names["studio.jobs.finished"].data.data_points[0]
        assert dict(point.attributes) == {"job.kind": FAIL_KIND, "job.pool": "render", "job.outcome": "failed"}
        assert "studio.jobs.duration" in names
    finally:
        jobs.meter_provider(reset=True)


# --- 5.3 logs ------------------------------------------------------------------------------------------------


def test_job_error_line_has_job_and_trace_ids_and_no_token(spans, person):
    buf = io.StringIO()
    logs.configure("json", stream=buf, level="INFO")
    try:
        clear_queue()
        job_id = enqueue(person, FAIL_KIND)
        Worker(["render"]).run(claim_until("render", job_id))
    finally:
        logs.reset()
    lines = [json.loads(x) for x in buf.getvalue().splitlines() if x.strip()]
    failed = next(x for x in lines if x.get("logger") == "studio.worker" and "failed" in x["event"])
    assert failed["job_id"] == str(job_id) and len(failed["trace_id"]) == 32
    job_span = next(s for s in spans.get_finished_spans() if s.name == f"job {FAIL_KIND}")
    assert failed["trace_id"] == format(job_span.context.trace_id, "032x")
    token_line = next(x for x in lines if x.get("logger") == "studio.render")
    assert "stu_live0123456789abcdef" not in json.dumps(lines) and "redacted" in token_line["event"].lower()


def test_request_lines_carry_the_request_id(person):
    buf = io.StringIO()
    logs.configure("json", stream=buf, level="INFO")
    try:
        from fastapi import APIRouter

        from studio.main import app
        router = APIRouter()

        @router.get("/api/_test/log-line")
        def _line():
            import logging
            logging.getLogger("studio.test").info("hello from a request")
            return {}

        if not any(getattr(r, "path", "") == "/api/_test/log-line" for r in app.routes):
            app.include_router(router)
        r = person.client.get("/api/_test/log-line", headers={"X-Request-ID": "req-abc123"})
        assert r.status_code == 200 and r.headers["X-Request-ID"] == "req-abc123"
    finally:
        logs.reset()
    line = next(json.loads(x) for x in buf.getvalue().splitlines() if "hello from a request" in x)
    assert line["request_id"] == "req-abc123" and len(line["trace_id"]) == 32


# --- 5.4 error reports ---------------------------------------------------------------------------------------


class _Collector(http.server.BaseHTTPRequestHandler):
    received: list[bytes] = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.headers.get("content-encoding") == "gzip":
            body = gzip.decompress(body)
        _Collector.received.append(body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


def _events(raw: list[bytes]) -> list[dict]:
    out = []
    for body in raw:
        lines = body.split(b"\n")
        for i in range(1, len(lines) - 1, 2):
            head = json.loads(lines[i])
            if head.get("type") == "event":
                out.append(json.loads(lines[i + 1]))
    return out


def test_error_report_only_with_dsn_and_scrubbed(monkeypatch, spans, person):
    import sentry_sdk
    from fastapi import APIRouter

    from studio.main import app

    assert errors.setup() is False  # no SENTRY_DSN: nothing starts
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Collector.received = []
    monkeypatch.setenv("SENTRY_DSN", f"http://publickey@127.0.0.1:{server.server_port}/1")
    monkeypatch.setattr(errors, "_enabled", False)
    router = APIRouter()

    @router.post("/api/_test/boom")
    def _boom(body: dict):
        raise RuntimeError("render queue exploded")

    if not any(getattr(r, "path", "") == "/api/_test/boom" for r in app.routes):
        app.include_router(router)
    try:
        assert errors.setup() is True
        from fastapi.testclient import TestClient
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post("/api/_test/boom", json={"script": "the secret third act"},
                   headers={"Authorization": "Bearer stu_abcdefghijklmnop", "Cookie": "studio_session=s3cr3tvalue",
                            "X-CSRF-Token": "csrfvalue123"})
        assert r.status_code in (403, 500)  # CSRF or the error: the report is what is tested
        sentry_sdk.flush(5)
    finally:
        sentry_sdk.get_client().close()
        server.shutdown()
        monkeypatch.setattr(errors, "_enabled", False)
    events = _events(_Collector.received)
    assert len(events) == 1, events
    ev = events[0]
    raw = json.dumps(ev)
    assert ev["release"].startswith("studio@")
    assert "secret third act" not in raw and "s3cr3tvalue" not in raw and "stu_abcdefghijklmnop" not in raw
    assert "csrfvalue123" not in raw
    headers = {k.lower() for k in (ev.get("request", {}).get("headers") or {})}
    assert not headers & {"authorization", "cookie", "x-csrf-token"}
    server_span = next(s for s in spans.get_finished_spans() if "boom" in (s.attributes or {}).get("http.route", ""))
    assert ev["contexts"]["trace"]["trace_id"] == format(server_span.context.trace_id, "032x")
