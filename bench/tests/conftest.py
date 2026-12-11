# SPDX-License-Identifier: AGPL-3.0-or-later
"""Harness tests: the mock generation provider, a scripted judge, and no network at all."""
from __future__ import annotations

import os
import pathlib
import socket
from typing import Any

import pytest

os.environ.setdefault("STUDIO_ENV", "test")   # the gateway then refuses any real model

TINY = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "tiny"
TINY_REGISTER = TINY / "register.yaml"


class NoNetwork(AssertionError):
    pass


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to open a network connection fails the test."""
    real_connect = socket.socket.connect

    def connect(self, address, *a, **kw):
        if self.family == getattr(socket, "AF_UNIX", None):
            return real_connect(self, address, *a, **kw)
        raise NoNetwork(f"network call to {address!r} during a harness test")

    def refuse(*a, **kw):
        raise NoNetwork(f"network lookup {a[:2]!r} during a harness test")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


class ScriptedJudge:
    """The evals judge, scripted: every criterion holds, except on attempts whose label is in `fail`."""
    name = "fake"

    def __init__(self, fail: tuple[str, ...] = ()):
        self.fail = fail
        self.calls: list[Any] = []

    def complete(self, req, stream):
        from studio.llm.base import Result
        self.calls.append(req)
        keys = req.schema["properties"]["criteria"]["items"]["properties"]["key"]["enum"]
        bad = any(f in req.prompt for f in self.fail)
        data = {"criteria": [{"key": k, "score": 0.0 if bad else 1.0, "note": "scripted", "failed_tiles": []}
                             for k in keys], "notes": "scripted judge"}
        return Result(text="", data=data, model=req.model, cost_usd=None)


@pytest.fixture
def judge():
    return ScriptedJudge()


@pytest.fixture
def generations(monkeypatch):
    """Every request the mock provider receives, in order."""
    from studio.generation.providers import mock
    seen: list[Any] = []
    real = mock.MockProvider.generate

    async def generate(self, req, acct, ctx):
        seen.append(req)
        return await real(self, req, acct, ctx)

    monkeypatch.setattr(mock.MockProvider, "generate", generate)
    return seen
