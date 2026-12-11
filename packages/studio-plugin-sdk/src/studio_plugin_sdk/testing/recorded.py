# SPDX-License-Identifier: MIT
"""Recorded HTTP for plugin tests: httpx requests are answered from a cassette instead of the network.

A cassette is JSON:

    {"interactions": [
      {"request": {"method": "POST", "url": "https://api.vendor.example/v1/jobs"},
       "response": {"status": 200, "json": {"id": "job-1"}},
       "paid": true},                                   # this call starts paid work
      {"request": {"method": "GET", "url": "https://api.vendor.example/v1/jobs/job-1"},
       "response": {"status": 200, "json": {"state": "running"}}},
      ...]}

Requests match on method and URL (query included). Interactions for the same request are served in order;
the last one repeats. A request with no recorded answer is an error and counts as a network attempt.
Responses may carry `json`, `text` or `body_base64`, and `headers`.
"""
from __future__ import annotations

import base64
import contextlib
import dataclasses
import json
import pathlib
from collections.abc import Iterator
from typing import Any

import httpx


class NotRecorded(httpx.TransportError):
    """The plugin made a request the cassette has no answer for."""


@dataclasses.dataclass
class Call:
    method: str
    url: str
    paid: bool
    recorded: bool


class Recorder:
    def __init__(self, interactions: list[dict[str, Any]]):
        self.interactions = interactions
        self.used: set[int] = set()
        self.calls: list[Call] = []

    @classmethod
    def load(cls, cassette: str | pathlib.Path | dict | list | None) -> Recorder:
        if cassette is None:
            return cls([])
        if isinstance(cassette, (str, pathlib.Path)):
            cassette = json.loads(pathlib.Path(cassette).read_text())
        if isinstance(cassette, dict):
            cassette = cassette.get("interactions", [])
        return cls(list(cassette))

    @property
    def paid_calls(self) -> list[Call]:
        return [c for c in self.calls if c.paid]

    @property
    def unrecorded(self) -> list[Call]:
        return [c for c in self.calls if not c.recorded]

    def answer(self, request: httpx.Request) -> httpx.Response:
        method, url = request.method.upper(), str(request.url)
        matches = [i for i, it in enumerate(self.interactions)
                   if it["request"]["method"].upper() == method and it["request"]["url"] == url]
        if not matches:
            self.calls.append(Call(method, url, False, False))
            raise NotRecorded(f"no recorded answer for {method} {url}", request=request)
        fresh = [i for i in matches if i not in self.used]
        i = fresh[0] if fresh else matches[-1]
        self.used.add(i)
        it = self.interactions[i]
        self.calls.append(Call(method, url, bool(it.get("paid")), True))
        r = it["response"]
        kw: dict[str, Any] = {"headers": r.get("headers", {})}
        if "json" in r:
            kw["json"] = r["json"]
        elif "body_base64" in r:
            kw["content"] = base64.b64decode(r["body_base64"])
        else:
            kw["text"] = r.get("text", "")
        return httpx.Response(r.get("status", 200), request=request, **kw)


@contextlib.contextmanager
def recorded_http(cassette: str | pathlib.Path | dict | list | None) -> Iterator[Recorder]:
    """Answer every httpx request (sync and async clients) from the cassette for the duration."""
    rec = Recorder.load(cassette)
    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_sync = httpx.HTTPTransport.handle_request

    async def handle_async(self, request):
        return rec.answer(request)

    def handle_sync(self, request):
        return rec.answer(request)

    httpx.AsyncHTTPTransport.handle_async_request = handle_async
    httpx.HTTPTransport.handle_request = handle_sync
    try:
        yield rec
    finally:
        httpx.AsyncHTTPTransport.handle_async_request = real_async
        httpx.HTTPTransport.handle_request = real_sync
