# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job kinds: each kind has one handler and runs in one worker pool.

    @handler("demo.echo", pool="llm", api=True, input_model=EchoInput)
    def echo(ctx: JobContext) -> dict: ...

`api=True` lets the kind be started through POST /api/projects/{id}/jobs; other kinds are started
only by server code. Later changes add their handlers in their own modules and list them in
HANDLER_MODULES.
"""
from __future__ import annotations

import dataclasses
import importlib
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

POOLS = ("llm", "gen", "render")
HANDLER_MODULES = ["studio.jobs.demo", "studio.mail.jobs", "studio.readaloud.jobs", "studio.writing.jobs", "studio.writing.critique", "studio.writing.script", "studio.preproduction.beatgrid.jobs", "studio.preproduction.breakdown.jobs", "studio.references.jobs", "studio.preproduction.cards", "studio.generation.runner", "studio.generation.keyframes", "studio.takes.salvage", "studio.takes.blocking", "studio.takes.video", "studio.takes.selects", "studio.takes.batch", "studio.takes.region", "studio.takes.sound", "studio.review.check_jobs", "studio.learning.sync", "studio.edit.render", "studio.delivery.otio_export", "studio.copilot.reply", "studio.edit.upscale", "studio.workflows.jobs", "studio.evals.online", "studio.evals.monitors", "studio.evals.textruns", "studio.evals.labels", "studio.arena.service"]


@dataclasses.dataclass(frozen=True)
class Handler:
    kind: str
    pool: str
    fn: Callable[..., Any]
    api: bool = False
    max_attempts: int = 3
    input_model: type[BaseModel] | None = None


HANDLERS: dict[str, Handler] = {}


def handler(kind: str, pool: str, *, api: bool = False, max_attempts: int = 3,
            input_model: type[BaseModel] | None = None):
    if pool not in POOLS:
        raise ValueError(f"unknown pool {pool!r} (pools: {', '.join(POOLS)})")

    def deco(fn):
        HANDLERS[kind] = Handler(kind, pool, fn, api, max_attempts, input_model)
        return fn

    return deco


def load_handlers() -> dict[str, Handler]:
    for name in HANDLER_MODULES:
        importlib.import_module(name)
    return HANDLERS


def get(kind: str) -> Handler | None:
    load_handlers()
    return HANDLERS.get(kind)
