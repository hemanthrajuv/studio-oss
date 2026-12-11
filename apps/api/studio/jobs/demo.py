# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo handlers: they prove the queue end to end and drive the web app's demo job button."""
from __future__ import annotations

import time

from pydantic import BaseModel, Field

from studio.jobs.context import JobContext
from studio.jobs.registry import handler


class EchoInput(BaseModel):
    message: str = Field(default="Hello from the job queue", max_length=1000)
    steps: int = Field(default=5, ge=1, le=50)
    delay: float = Field(default=0.3, ge=0, le=5)


@handler("demo.echo", pool="llm", api=True, input_model=EchoInput)
def echo(ctx: JobContext) -> dict:
    """Report `steps` progress messages, stream the message word by word, return it."""
    args = EchoInput(**ctx.input)
    for i in range(1, args.steps + 1):
        ctx.check()
        ctx.progress(f"Step {i} of {args.steps}", step=i, of=args.steps)
        time.sleep(args.delay)
    for word in args.message.split(" "):
        ctx.text(word + " ")
    return {"echo": args.message, "steps": args.steps}


class FlakyInput(BaseModel):
    fail_times: int = Field(default=1, ge=0)


@handler("demo.flaky", pool="llm", input_model=FlakyInput)
def flaky(ctx: JobContext) -> dict:
    """Fail the first `fail_times` attempts, then succeed."""
    if ctx.attempt <= FlakyInput(**ctx.input).fail_times:
        raise RuntimeError(f"flaky failure on attempt {ctx.attempt}")
    return {"attempt": ctx.attempt}


class SleepInput(BaseModel):
    seconds: float = Field(default=2.0, ge=0, le=600)


@handler("demo.sleep", pool="gen", input_model=SleepInput)
def sleep(ctx: JobContext) -> dict:
    """Occupy a generation worker for a while, stopping early when cancelled."""
    end = time.monotonic() + SleepInput(**ctx.input).seconds
    while time.monotonic() < end:
        ctx.check()
        time.sleep(0.05)
    return {"slept": True}


class WriteInput(BaseModel):
    prompt: str = Field(default="Write one line about a lighthouse at dawn.", max_length=4000)
    model: str = Field(default="claude-haiku-5-5", max_length=100)


@handler("demo.write", pool="llm", api=True, input_model=WriteInput)
def write(ctx: JobContext) -> dict:
    """A streamed model call through the gateway (fake adapter in tests)."""
    args = WriteInput(**ctx.input)
    ctx.progress("Writing")
    out = ctx.llm("demo.write", "You are a concise writer.", args.prompt, args.model, stream=True)
    return {"text": out.text}
