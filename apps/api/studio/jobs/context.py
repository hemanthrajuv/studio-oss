# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a job handler gets: its input, and ways to report progress and notice cancellation."""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any

from studio.jobs import queue


class Cancelled(Exception):
    """Raised by ctx.check() once the job has been cancelled; the worker records nothing more."""


class JobContext:
    CHECK_EVERY = 1.0  # seconds between database checks in cancelled()

    def __init__(self, job: queue.Claimed):
        self.job = job
        self._lost = threading.Event()
        self._checked = 0.0

    # identity -------------------------------------------------------------------------------
    @property
    def id(self) -> uuid.UUID:
        return self.job.id

    @property
    def company_id(self) -> uuid.UUID:
        return self.job.company_id

    @property
    def project_id(self) -> uuid.UUID | None:
        return self.job.project_id

    @property
    def input(self) -> dict[str, Any]:
        """The job's input as enqueued, without the trace context telemetry keeps there (`_trace`)."""
        inp = self.job.input
        return {k: v for k, v in inp.items() if k != "_trace"} if isinstance(inp, dict) and "_trace" in inp else inp

    @property
    def attempt(self) -> int:
        return self.job.attempt

    # reporting ------------------------------------------------------------------------------
    def progress(self, message: str, **extra: Any) -> None:
        """A progress message for people watching the job."""
        queue.emit(self.job, "progress", {"message": message, **extra})

    def text(self, chunk: str) -> None:
        """Part of the text being written (streamed drafts)."""
        if chunk:
            queue.emit(self.job, "text", {"chunk": chunk})

    # cancellation ---------------------------------------------------------------------------
    def cancelled(self) -> bool:
        """True once the job was cancelled (or this worker lost it). Cheap to call often."""
        if self._lost.is_set():
            return True
        now = time.monotonic()
        if now - self._checked >= self.CHECK_EVERY:
            self._checked = now
            if not queue.is_current(self.job):
                self._lost.set()
        return self._lost.is_set()

    def check(self) -> None:
        if self.cancelled():
            raise Cancelled()

    def mark_lost(self) -> None:
        self._lost.set()

    # model calls ----------------------------------------------------------------------------
    def llm(self, feature: str, system: str, prompt: str, model: str, *, schema: dict | None = None,
            stream: bool = False, **kw: Any):
        """A model call through the gateway, recorded against this job; streamed text becomes
        `text` events when stream=True."""
        from studio.llm import gateway

        def on_text(chunk: str) -> None:
            self.check()  # a cancelled job stops the model call mid-stream
            self.text(chunk)

        return gateway.complete(feature=feature, system=system, prompt=prompt, model=model, schema=schema,
                                stream=on_text if stream else None, company_id=self.company_id,
                                project_id=self.project_id, job_id=self.id,
                                user_id=self.job.created_by, **kw)
