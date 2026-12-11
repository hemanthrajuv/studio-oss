# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generation runs in the gen worker pool.

One job runs one generation (one output item): it decrypts the workspace's account, calls the provider's
generate(), polls status() every POLL seconds (the worker's heartbeat renews the lease meanwhile) and turns
status changes into job progress events, stores the outputs as project media, and writes a
`generation_runs` row with the verbatim error, measured cost, GPU seconds, wall time and peak memory.

- A cancelled job (foundations' cancel route) is noticed through ctx.cancelled(); the provider is told to
  stop when it supports cancel, and the run ends `cancelled`.
- A failure is stored with the provider's own words. Foundations' retry applies only when nothing was
  charged; a charged failure fails the job at once, so money is never spent twice without a new yes.
- Every finished run that cost money or GPU time goes to `usage.record(source="generation")`.

Callers enqueue with `enqueue_run(db, ...)`; feature job kinds (gen.keyframe, gen.lock_test) call
`execute(ctx)` and register a target hook that links the stored media to their row.
"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import hashlib
import logging
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from studio.db import tenant_session
from studio.db.models import Asset
from studio.generation.models import GenerationRun
from studio.generation.providers import credentials, registry
from studio.generation.providers.contract import (
    Account, GenRequest, Handle, ProviderError, RunContext, Status, supports_cancel)
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler

log = logging.getLogger("studio.generation")
POLL = 1.0
KIND = "gen.run"

# target kind -> fn(db, target: dict, run: GenerationRun, asset_ids: list[UUID]) called in the transaction
# that stores the outputs (keyframes link their row here)
TARGET_HOOKS: dict[str, Callable[..., None]] = {}


class RunInput(BaseModel):
    request: dict[str, Any]
    quote_id: str | None = None
    target: dict[str, Any] = {}
    retry_of: str | None = None


def enqueue_run(db, company_id: uuid.UUID, project_id: uuid.UUID, request: GenRequest, *,
                created_by: uuid.UUID | None, quote_id: uuid.UUID | None = None, target: dict | None = None,
                kind: str = KIND, retry_of: uuid.UUID | None = None):
    """Queue one generation (in the caller's transaction, company set)."""
    payload = RunInput(request=request.model_dump(mode="json"), quote_id=str(quote_id) if quote_id else None,
                       target=target or {}, retry_of=str(retry_of) if retry_of else None)
    return queue.enqueue(db, company_id, kind, payload.model_dump(mode="json"), project_id=project_id,
                         created_by=created_by)


def _reference_loader(company_id, media_id: str) -> Callable[[], bytes]:
    def load() -> bytes:
        from studio.media.store import get_store
        with tenant_session(company_id) as db:
            asset = db.get(Asset, uuid.UUID(media_id))
            if asset is None:
                raise ProviderError(f"reference picture {media_id} is gone")
            key = asset.key
        return get_store().get(key)
    return load


def build_request(company_id, data: dict) -> GenRequest:
    """The stored request with byte loaders for references that name project media (`media_id`)."""
    req = GenRequest(**data)

    def wire(r):
        return r.model_copy(update={"loader": _reference_loader(company_id, r.media_id)}) if r and r.media_id else r
    return req.model_copy(update={"references": [wire(r) for r in req.references], "mask": wire(req.mask)})


@dataclasses.dataclass
class Outcome:
    run_id: uuid.UUID
    status: Status
    asset_ids: list[uuid.UUID]


def _start_run(ctx: JobContext, inp: RunInput, req: GenRequest, provider_id: str) -> uuid.UUID:
    with tenant_session(ctx.company_id) as db:
        run = db.query(GenerationRun).filter(GenerationRun.job_id == ctx.id).one_or_none()
        if run is None:
            run = GenerationRun(company_id=ctx.company_id, project_id=ctx.project_id, job_id=ctx.id,
                                created_by=ctx.job.created_by, provider_id=provider_id, model_id=req.model_id,
                                operation=req.operation, request=inp.request,
                                quote_id=uuid.UUID(inp.quote_id) if inp.quote_id else None,
                                retry_of=uuid.UUID(inp.retry_of) if inp.retry_of else None,
                                target=inp.target, attempts=ctx.attempt)
            db.add(run)
        else:  # a retried attempt of the same job keeps one row
            run.attempts, run.state, run.error, run.finished_at = ctx.attempt, "running", None, None
            run.started_at = dt.datetime.now(dt.UTC)
        db.flush()
        return run.id


def _update_run(company_id, run_id, **fields) -> None:
    with tenant_session(company_id) as db:
        run = db.get(GenerationRun, run_id)
        for k, v in fields.items():
            setattr(run, k, v)


def _dec(x) -> Decimal | None:
    return None if x is None else Decimal(str(round(float(x), 6)))


def _store_outputs(ctx: JobContext, run_id: uuid.UUID, status: Status, inp: RunInput) -> list[uuid.UUID]:
    from studio.media.store import get_store
    store = get_store()
    ids: list[uuid.UUID] = []
    keys: list[str] = []
    try:
        with tenant_session(ctx.company_id) as db:
            for out in status.outputs:
                asset_id = uuid.uuid4()
                key = f"{ctx.company_id}/{ctx.project_id}/{asset_id}"
                store.put(key, out.data, out.content_type)
                keys.append(key)
                db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=ctx.project_id, key=key,
                             filename=out.filename[:255], content_type=out.content_type, size=len(out.data),
                             sha256=hashlib.sha256(out.data).hexdigest(), created_by=ctx.job.created_by))
                ids.append(asset_id)
            db.flush()
            run = db.get(GenerationRun, run_id)
            run.state, run.output_media_ids, run.finished_at = "succeeded", ids, dt.datetime.now(dt.UTC)
            _measure(run, status)
            hook = TARGET_HOOKS.get(str(inp.target.get("kind") or ""))
            if hook is not None:
                hook(db, inp.target, run, ids)
            _record_usage(db, run)
    except Exception:
        for key in keys:
            try:
                store.delete(key)
            except Exception:  # noqa: BLE001
                log.warning("could not remove stored output %s after a failed save", key)
        raise
    return ids


def _measure(run: GenerationRun, status: Status) -> None:
    run.cost_usd = _dec(status.cost_usd or 0)
    run.gpu_seconds = _dec(status.gpu_seconds)
    run.wall_s = _dec(status.wall_s)
    run.peak_vram_mb = _dec(status.peak_vram_mb)
    run.charged = bool(status.charged)


def _record_usage(db, run: GenerationRun) -> None:
    if not (run.cost_usd or run.gpu_seconds) and run.state != "succeeded":
        return  # nothing ran and nothing was spent: no charge is recorded
    # one ledger entry per attempt: a retried run that ran on the GPU twice cost twice
    from studio import usage
    usage.record(db, company_id=run.company_id, source="generation", provider=run.provider_id, model=run.model_id,
                 ref_kind="generation_run", ref_id=f"{run.id}#{run.attempts}", cost_usd=run.cost_usd or 0,
                 gpu_seconds=run.gpu_seconds or 0, ok=run.state == "succeeded", project_id=run.project_id,
                 user_id=run.created_by, stage_kind="generation")


def _fail_run(ctx: JobContext, run_id: uuid.UUID, status: Status) -> None:
    with tenant_session(ctx.company_id) as db:
        run = db.get(GenerationRun, run_id)
        run.state, run.error, run.finished_at = "failed", status.error, dt.datetime.now(dt.UTC)
        _measure(run, status)
        _record_usage(db, run)


def _fail_job(ctx: JobContext, error: str, *, retry: bool) -> None:
    """Record the provider's words as the job's error (verbatim), retrying only when allowed."""
    job = ctx.job if retry else dataclasses.replace(ctx.job, max_attempts=ctx.job.attempt)
    queue.fail(job, error)
    raise Cancelled()  # the outcome is recorded; the worker records nothing more


async def _drive(ctx: JobContext, provider, req: GenRequest, acct: Account, run_id: uuid.UUID,
                 quote_id: str | None = None) -> Status:
    last: list[Any] = [None]

    def progress(message: str, fraction: float | None = None) -> None:
        if (message, fraction) != last[0]:
            last[0] = (message, fraction)
            ctx.progress(message, **({"fraction": round(fraction, 4)} if fraction is not None else {}))

    rctx = RunContext(run_id=str(run_id), job_id=str(ctx.id), company_id=str(ctx.company_id), quote_id=quote_id,
                      project_id=str(ctx.project_id) if ctx.project_id else None, progress=progress,
                      cancelled=ctx.cancelled)
    started = time.monotonic()
    h: Handle = await provider.generate(req, acct, rctx)
    await asyncio.to_thread(_update_run, ctx.company_id, run_id, provider_handle=h.model_dump(mode="json"))
    while True:
        if await asyncio.to_thread(ctx.cancelled):
            if supports_cancel(provider):
                try:
                    await provider.cancel(h, acct)
                except Exception as e:  # noqa: BLE001 - the job is cancelled either way
                    log.warning("provider %s cancel failed: %s", provider.id, e)
            return Status(state="cancelled", message="Cancelled", wall_s=round(time.monotonic() - started, 3))
        s = await provider.status(h, acct)
        if s.message or s.progress is not None:
            progress(s.message or s.state, s.progress)
        if s.final:
            if s.wall_s is None:
                s.wall_s = round(time.monotonic() - started, 3)
            return s
        await asyncio.sleep(POLL)


def execute(ctx: JobContext) -> dict:
    """Run the job's generation to an outcome (see module docstring), as a `generation` span."""
    from studio.learning import tracer
    model = str((ctx.input.get("request") or {}).get("model_id") or "")
    with tracer.span("generation", model or ctx.kind, model=model or None) as sp:
        out = _execute(ctx)
        sp.set(cost_usd=out.get("cost_usd"), refs={"run_id": out["run_id"], "media_ids": out["media_ids"]})
        return out


def _execute(ctx: JobContext) -> dict:
    inp = RunInput(**ctx.input)
    req = build_request(ctx.company_id, inp.request)
    provider_id = registry.provider_of(req.model_id)
    run_id = _start_run(ctx, inp, req, provider_id)
    provider = registry.get(provider_id)
    if provider is None:
        status = Status(state="failed", error=f"Provider {provider_id} is not installed or failed to load.")
        _fail_run(ctx, run_id, status)
        _fail_job(ctx, status.error, retry=False)
    try:
        with tenant_session(ctx.company_id) as db:
            acct = credentials.account(db, ctx.company_id, provider_id)
    except credentials.CannotDecrypt as e:
        status = Status(state="failed", error=str(e))
        _fail_run(ctx, run_id, status)
        _fail_job(ctx, status.error, retry=False)
    if acct is None:
        if getattr(provider, "requires_account", True):
            status = Status(state="failed", error=f"No account is saved for {provider_id}.")
            _fail_run(ctx, run_id, status)
            _fail_job(ctx, status.error, retry=False)
        acct = Account(provider_id=provider_id, company_id=str(ctx.company_id))

    try:
        status = asyncio.run(_drive(ctx, provider, req, acct, run_id, inp.quote_id))
    except ProviderError as e:
        status = Status(state="failed", error=str(e), charged=e.charged)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - a provider bug fails the run with its message
        log.exception("provider %s crashed", provider_id)
        status = Status(state="failed", error=f"{type(e).__name__}: {e}")

    if status.state == "cancelled":
        _update_run(ctx.company_id, run_id, state="cancelled", finished_at=dt.datetime.now(dt.UTC),
                    wall_s=_dec(status.wall_s))
        raise Cancelled()
    if status.state == "failed":
        error = credentials.redact(status.error or "The provider reported a failure without a message.")
        status.error = error
        _fail_run(ctx, run_id, status)
        _fail_job(ctx, error, retry=not status.charged)
    asset_ids = _store_outputs(ctx, run_id, status, inp)
    return {"run_id": str(run_id), "media_ids": [str(a) for a in asset_ids],
            "cost_usd": status.cost_usd, "gpu_seconds": status.gpu_seconds, "wall_s": status.wall_s,
            "peak_vram_mb": status.peak_vram_mb}


@handler(KIND, pool="gen", input_model=RunInput)
def gen_run(ctx: JobContext) -> dict:
    return execute(ctx)

