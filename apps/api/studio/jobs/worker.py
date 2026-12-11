# SPDX-License-Identifier: AGPL-3.0-or-later
"""The worker: claims jobs of its pools and runs their handlers.

    python -m studio.worker --pools llm,gen,render [--concurrency 2]

Each pool gets its own threads, so a busy pool never blocks another. While a handler runs, a
heartbeat renews the job's lease; when the heartbeat finds the job cancelled (or reaped), the
handler sees ctx.cancelled() turn true. Expired leases of dead workers are requeued by the reaper,
which every worker runs now and then.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback

from studio.config import get_settings
from studio.jobs import queue, registry
from studio.jobs.context import Cancelled, JobContext

log = logging.getLogger("studio.worker")


class Worker:
    def __init__(self, pools: list[str], concurrency: int = 1, poll: float | None = None):
        unknown = set(pools) - set(registry.POOLS)
        if unknown:
            raise ValueError(f"unknown pools: {', '.join(sorted(unknown))}")
        self.pools = pools
        self.concurrency = concurrency
        self.poll = poll if poll is not None else get_settings().job_poll_seconds
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []
        self._reaped_at = 0.0
        self._reap_lock = threading.Lock()
        registry.load_handlers()

    # lifecycle ------------------------------------------------------------------------------
    def start(self) -> Worker:
        for pool in self.pools:
            for i in range(self.concurrency):
                t = threading.Thread(target=self._loop, args=(pool,), name=f"worker-{pool}-{i}", daemon=True)
                t.start()
                self.threads.append(t)
        return self

    def stop(self, timeout: float = 10) -> None:
        self.stop_event.set()
        for t in self.threads:
            t.join(timeout)

    def __enter__(self) -> Worker:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # work -----------------------------------------------------------------------------------
    def _loop(self, pool: str) -> None:
        while not self.stop_event.is_set():
            try:
                self._maybe_reap()
                job = queue.claim(pool)
            except Exception:  # database down: wait and retry, never die
                log.exception("claim failed in pool %s", pool)
                self.stop_event.wait(min(5.0, self.poll * 10))
                continue
            if job is None:
                self.stop_event.wait(self.poll)
                continue
            self.run(job)

    def _maybe_reap(self) -> None:
        every = max(1.0, get_settings().job_lease_seconds / 2)
        if time.monotonic() - self._reaped_at < every or not self._reap_lock.acquire(blocking=False):
            return
        try:
            self._reaped_at = time.monotonic()
            for job_id, state in queue.reap():
                log.warning("job %s lease expired; now %s", job_id, state)
        finally:
            self._reap_lock.release()

    def run(self, job: queue.Claimed) -> None:
        """Run one claimed job to an outcome."""
        ctx = JobContext(job)
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job, ctx, done), daemon=True)
        beat.start()
        from studio.learning import tracer  # one run trace per job (learning-loop 3.1)
        from studio.telemetry import jobs as job_telemetry
        from studio.telemetry import logs as log_context
        jid = log_context.job_id.set(str(job.id))
        try:
            with job_telemetry.job_span(job), tracer.job_trace(job):  # OpenTelemetry span: open-source-release 5.2
                h = registry.get(job.kind)
                if h is None:
                    raise LookupError(f"no handler for job kind {job.kind!r}")
                result = h.fn(ctx)
        except Cancelled:
            return
        except Exception as e:  # the handler's failure is the job's failure
            if ctx.cancelled():
                return
            log.warning("job %s (%s) attempt %s failed: %s", job.id, job.kind, job.attempt, e)
            log.debug("%s", traceback.format_exc())
            from studio.telemetry import errors as error_reports
            error_reports.capture(e)  # only when SENTRY_DSN is set
            queue.fail(job, f"{type(e).__name__}: {e}", retry=not getattr(e, "no_retry", False))
        else:
            queue.succeed(job, result)
        finally:
            log_context.job_id.reset(jid)
            log_context.job_trace_id.set(None)
            done.set()
            beat.join(5)

    def _heartbeat(self, job: queue.Claimed, ctx: JobContext, done: threading.Event) -> None:
        every = max(0.2, get_settings().job_lease_seconds / 3)
        while not done.wait(every):
            try:
                if not queue.renew(job):
                    ctx.mark_lost()
                    return
            except Exception:
                log.exception("lease renewal failed for job %s", job.id)


def main(argv: list[str] | None = None) -> None:
    import argparse
    import signal

    ap = argparse.ArgumentParser(prog="python -m studio.worker", description="Run Studio background jobs.")
    ap.add_argument("--pools", default=",".join(registry.POOLS),
                    help=f"comma-separated pools to serve (default: {','.join(registry.POOLS)})")
    ap.add_argument("--concurrency", type=int, default=1, help="jobs run at once per pool (default 1)")
    args = ap.parse_args(argv)
    from studio import telemetry
    telemetry.setup(service="studio-worker")  # logs, traces, metrics, error reports as configured
    telemetry.jobs.register_queue_gauges()
    pools = [p.strip() for p in args.pools.split(",") if p.strip()]
    worker = Worker(pools, args.concurrency).start()
    log.info("worker started: pools=%s concurrency=%s", ",".join(pools), args.concurrency)
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    stopping.wait()
    log.info("stopping: finishing running jobs")
    worker.stop(timeout=60)
