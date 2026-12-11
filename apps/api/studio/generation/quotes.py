# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quotes: the price of a generation request before anything runs, and the only way paid work starts.

A quote stores the exact work server-side (`request.runs`: one GenRequest and target per output item), so
accepting it runs exactly what was priced; a client cannot quote cheap and run expensive.

    q = create(db, auth, project_id, purpose="keyframe_draft", runs=[RunSpec(request, target), ...])
    result = accept(db, auth, quote_id, acknowledged=[...], via="app")

- `create` asks each run's provider for an estimate, groups the runs into items (model, operation, count,
  unit price, amount), adds GPU time and the licence warnings of every model used, and stores the quote with
  a 15-minute expiry. A quote with total 0 and no warnings is accepted on the spot and its runs queued
  (local runs), still inside the budget for GPU hours.
- `accept` takes a project-scoped advisory lock, then refuses when the quote is not open, has expired (a
  fresh quote is offered), costs more on re-estimate (refused, the new quote offered), has warnings that
  were not acknowledged, or would pass the project's or generation stage's budget once added to recorded
  spend and to accepted quotes whose runs are still going. Then it records who said yes, how
  (`accepted_via`) and queues one gen job per run.

Refusals that leave a new quote behind are returned as `Refusal` values, not raised, so the caller's
transaction commits the new quote before answering 409.

Purposes may register `ACCEPT_HOOKS[purpose] = fn(db, quote, index, run) -> target` to create their own rows
(keyframes) when the runs are queued.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.generation import licences, perms
from studio.generation.models import GenerationRun, Quote
from studio.generation.providers import credentials, registry
from studio.generation.providers.contract import Account, Estimate, GenRequest, ProviderError
from studio.people.permissions import allows
from studio.projects import budgets

EXPIRY = dt.timedelta(minutes=15)
VIAS = ("app", "copilot", "token", "workflow_run")
STAGE_KIND = "generation"
CENTS = Decimal("0.01")

# purpose -> fn(db, quote, index, run: dict) -> target dict; runs before each run is queued
ACCEPT_HOOKS: dict[str, Callable[[DB, Quote, int, dict], dict]] = {}


@dataclasses.dataclass
class RunSpec:
    request: GenRequest
    target: dict[str, Any] = dataclasses.field(default_factory=dict)
    label: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"request": self.request.model_dump(mode="json"), "target": self.target, "label": self.label}


@dataclasses.dataclass
class Refusal:
    """A refused acceptance: HTTP status, machine code, message, and extra fields (e.g. the new quote)."""
    status: int
    error: str
    detail: str
    extra: dict[str, Any] = dataclasses.field(default_factory=dict)


class QuoteError(Exception):
    """A quote could not be made (unknown model, provider down); the message is for people."""

    def __init__(self, error: str, detail: str):
        super().__init__(detail)
        self.error, self.detail = error, detail


def _d(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def money(v: Any) -> str:
    return f"${_d(v).quantize(CENTS, ROUND_HALF_UP):,.2f}"


def _run_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(1) as ex:  # called from inside a loop: use a fresh one
        return ex.submit(asyncio.run, coro).result()


def _account(db: DB, company_id: uuid.UUID, provider_id: str, provider) -> Account:
    try:
        acct = credentials.account(db, company_id, provider_id)
    except credentials.CannotDecrypt as e:
        raise QuoteError("provider_unavailable", str(e)) from None
    if acct is None:
        if getattr(provider, "requires_account", True):
            raise QuoteError("provider_unavailable", f"No account is saved for {provider_id}: add it in "
                                                     "Settings → Providers.")
        acct = Account(provider_id=provider_id, company_id=str(company_id))
    return acct


def estimate(db: DB, company_id: uuid.UUID, req: GenRequest) -> tuple[str, Estimate]:
    found = registry.find_model(req.model_id)
    if found is None:
        raise QuoteError("unknown_model", f"No installed provider offers {req.model_id}.")
    entry, _spec = found
    provider = registry.get(entry.id)
    if provider is None:
        raise QuoteError("provider_unavailable", f"Provider {entry.id} is not installed or failed to load.")
    acct = _account(db, company_id, entry.id, provider)
    try:
        est = _run_sync(provider.estimate(req, acct))
    except ProviderError as e:
        raise QuoteError("estimate_failed", credentials.redact(str(e))) from None
    return entry.id, est


def price(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, runs: Sequence[dict]) -> dict[str, Any]:
    """Items, totals and licence warnings for stored runs (dicts with a `request`)."""
    items: dict[tuple[str, str], dict[str, Any]] = {}
    total, gpu = Decimal(0), Decimal(0)
    for r in runs:
        req = GenRequest(**r["request"])
        provider_id, est = estimate(db, company_id, req)
        key = (req.model_id, req.operation)
        it = items.setdefault(key, {"model_id": req.model_id, "provider_id": provider_id,
                                    "operation": req.operation, "count": 0, "amount_usd": Decimal(0),
                                    "gpu_seconds": Decimal(0), "basis": est.basis,
                                    "price_source": est.price_source})
        it["count"] += max(1, req.count)
        it["amount_usd"] += _d(est.cost_usd)
        it["gpu_seconds"] += _d(est.gpu_seconds)
        total += _d(est.cost_usd)
        gpu += _d(est.gpu_seconds)
    out_items = []
    for it in items.values():
        unit = (it["amount_usd"] / it["count"]) if it["count"] else Decimal(0)
        out_items.append({**it, "unit_usd": str(unit.quantize(Decimal("0.000001"))),
                          "amount_usd": str(it["amount_usd"]), "gpu_seconds": str(it["gpu_seconds"])})
    warnings = []
    for model_id in dict.fromkeys(i["model_id"] for i in out_items):
        for w in licences.warnings_for(db, company_id, project_id, model_id):
            warnings.append({**w.as_dict(), "model_id": model_id, "key": f"{model_id}:{w.code}"})
    return {"items": out_items, "total_usd": total, "gpu_seconds": gpu, "warnings": warnings}


def create(db: DB, auth: Any, project_id: uuid.UUID, *, purpose: str, runs: Sequence[RunSpec | dict],
           context: dict[str, Any] | None = None, retry_of: uuid.UUID | None = None, via: str = "app",
           auto_run: bool = True) -> Quote:
    """Price the runs and store the quote; free quotes without warnings run at once (when within budget)."""
    stored = [r.as_dict() if isinstance(r, RunSpec) else dict(r) for r in runs]
    if not stored:
        raise QuoteError("nothing_to_run", "There is nothing to generate.")
    priced = price(db, auth.company_id, project_id, stored)
    q = Quote(company_id=auth.company_id, project_id=project_id, created_by=auth.user_id, purpose=purpose,
              request={"runs": stored, "context": context or {}}, items=priced["items"],
              total_usd=priced["total_usd"], gpu_seconds=priced["gpu_seconds"], warnings=priced["warnings"],
              expires_at=dt.datetime.now(dt.UTC) + EXPIRY, state="open", retry_of=retry_of)
    db.add(q)
    db.flush()
    if auto_run and is_free(q):
        _lock(db, project_id)
        if not budget_check(db, q)["would_exceed"]:
            _accept(db, auth, q, acknowledged=[], via=via)
    return q


def is_free(q: Quote) -> bool:
    return _d(q.total_usd) == 0 and not q.warnings


def needs_spend_right(q: Quote) -> bool:
    return _d(q.total_usd) > 0 or bool(q.warnings)


# --- reservations and the budget -------------------------------------------------------------------

def _lock(db: DB, project_id: uuid.UUID) -> None:
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"quotes:{project_id}"})


def reserved(db: DB, project_id: uuid.UUID, *, exclude: uuid.UUID | None = None) -> tuple[Decimal, Decimal]:
    """(usd, gpu seconds) still to be spent by accepted quotes: each accepted quote's share for the runs
    that have not finished yet (a run's own spend lands in usage when it finishes)."""
    usd, gpu = Decimal(0), Decimal(0)
    accepted = db.scalars(select(Quote).where(Quote.project_id == project_id, Quote.state == "accepted"))
    for q in accepted:
        if exclude is not None and q.id == exclude:
            continue
        n = len((q.request or {}).get("runs") or []) or 1
        done = db.scalar(select(func.count()).select_from(GenerationRun).where(
            GenerationRun.quote_id == q.id, GenerationRun.finished_at.is_not(None),
            GenerationRun.state.in_(("succeeded", "cancelled", "failed")))) or 0
        done += _dead_jobs(db, q.id)
        left = max(0, n - done)
        if left:
            usd += _d(q.total_usd) * left / n
            gpu += _d(q.gpu_seconds) * left / n
    return usd, gpu


def _dead_jobs(db: DB, quote_id: uuid.UUID) -> int:
    """Jobs of the quote that ended before a run row was written (cancelled while queued, crashed)."""
    return db.scalar(text(
        "select count(*) from jobs j where j.input->>'quote_id' = :q and j.state in ('failed', 'cancelled') "
        "and not exists (select 1 from generation_runs r where r.job_id = j.id)"), {"q": str(quote_id)}) or 0


def budget_check(db: DB, q: Quote) -> dict[str, Any]:
    r_usd, r_gpu = reserved(db, q.project_id, exclude=q.id)
    credits = _d(q.total_usd) + r_usd
    gpu_h = (_d(q.gpu_seconds) + r_gpu) / 3600
    res = budgets.check(db, q.project_id, STAGE_KIND, credits=credits, gpu_hours=gpu_h)
    res["reserved_usd"], res["reserved_gpu_seconds"] = r_usd, r_gpu
    return res


def budget_summary(db: DB, q: Quote) -> dict[str, Any]:
    """What the quote dialog shows: remaining budget (credits, GPU hours) or that no budget is set."""
    res = budget_check(db, q)
    rem = res["remaining"]
    is_set = any(v is not None for v in rem.values())
    def f(v):
        return None if v is None else float(v)
    return {"set": is_set, "remaining_usd": f(rem.get("credits")), "remaining_gpu_hours": f(rem.get("gpu_hours")),
            "reserved_usd": float(res["reserved_usd"]), "would_exceed": res["would_exceed"],
            "message": None if is_set else "No budget is set for this project."}


def _over_budget(db: DB, q: Quote, res: dict[str, Any]) -> Refusal:
    from studio import usage
    stage_id = usage.stage_of(db, q.project_id, STAGE_KIND)
    scopes = {s: (b, spent) for s, b, spent in budgets.scopes(db, q.project_id, stage_id)}
    metric = "credits" if "credits" in res["by"] else "gpu_hours"
    scope = res["exceeds"][metric]
    b, spent = scopes[scope]
    plan = budgets.plan_of(b)
    planned, used = plan.get(metric), spent.get(metric)
    short = res["by"][metric]
    name = "project budget" if scope == "project" else "generation stage budget"
    if metric == "credits":
        need = _d(q.total_usd)
        detail = (f"This quote ({money(need)}) would pass the {name}: {money(planned)} budget, {money(used)} "
                  f"spent" + (f", {money(res['reserved_usd'])} held by accepted quotes still running"
                              if res["reserved_usd"] else "") + f"; {money(short)} short.")
    else:
        detail = (f"This quote's GPU time would pass the {name}: {planned:.2f} GPU hours budgeted, "
                  f"{used:.2f} used; {short:.2f} hours short.")
    return Refusal(409, "over_budget", detail, {
        "budget": {"scope": scope, "metric": metric, "planned": float(planned), "spent": float(used),
                   "reserved": float(res["reserved_usd"] if metric == "credits"
                                     else res["reserved_gpu_seconds"] / 3600),
                   "shortfall": float(short)}})


# --- acceptance ------------------------------------------------------------------------------------

def _accept(db: DB, auth: Any, q: Quote, *, acknowledged: Sequence[str], via: str,
            run_id: uuid.UUID | None = None) -> list[uuid.UUID]:
    from studio.generation import runner
    q.state, q.accepted_by, q.accepted_at = "accepted", auth.user_id, dt.datetime.now(dt.UTC)
    q.accepted_via, q.accepted_run_id, q.acknowledged = via, run_id, list(acknowledged)
    job_ids = []
    hook = ACCEPT_HOOKS.get(q.purpose)
    for i, run in enumerate((q.request or {}).get("runs") or []):
        target = hook(db, q, i, run) if hook else dict(run.get("target") or {})
        job = runner.enqueue_run(db, q.company_id, q.project_id, GenRequest(**run["request"]),
                                 created_by=q.created_by, quote_id=q.id, target=target,
                                 retry_of=q.retry_of)
        job_ids.append(getattr(job, "id", job))
    db.flush()
    return job_ids


def may_accept(role: str | None, q: Quote) -> str | None:
    """The permission missing for `role` to accept `q`, or None."""
    need = perms.GENERATION_SPEND if needs_spend_right(q) else perms.GENERATION_RUN
    return None if allows(role, need) else need


def accept(db: DB, auth: Any, q: Quote, *, acknowledged: Sequence[str] = (), via: str = "app",
           run_id: uuid.UUID | None = None) -> Refusal | list[uuid.UUID]:
    """Say yes to `q` (already visible to `auth`, role checked by the caller). Returns the queued job ids
    or a Refusal; a refusal may have written a replacement quote, which the caller commits."""
    if via not in VIAS:
        raise ValueError(f"unknown via {via!r}")
    _lock(db, q.project_id)
    db.refresh(q, with_for_update=True)
    if q.state != "open":
        return Refusal(409, f"quote_{q.state}", {
            "accepted": "This quote was already accepted.", "used": "This quote was already used.",
            "refused": "This quote was replaced by a new one.", "expired": "This quote has expired.",
        }.get(q.state, f"This quote is {q.state}."), {"replaced_by": str(q.replaced_by) if q.replaced_by else None})
    now = dt.datetime.now(dt.UTC)
    if q.expires_at <= now:
        q.state = "expired"
        fresh = _replace(db, auth, q)
        return Refusal(409, "quote_expired", "This quote expired; here is a fresh one.", {"new_quote_id": str(fresh.id)})
    runs = (q.request or {}).get("runs") or []
    try:
        again = price(db, q.company_id, q.project_id, runs)
    except QuoteError as e:
        return Refusal(409, e.error, e.detail)
    if again["total_usd"] > _d(q.total_usd):
        q.state = "refused"
        fresh = _replace(db, auth, q, priced=again)
        return Refusal(409, "price_changed",
                       f"The price went up from {money(q.total_usd)} to {money(fresh.total_usd)}; "
                       f"the new quote needs a new yes.",
                       {"new_quote_id": str(fresh.id), "old_total_usd": float(q.total_usd),
                        "new_total_usd": float(fresh.total_usd)})
    codes = {w["key"] for w in q.warnings or []}
    missing = sorted(codes - set(acknowledged))
    if missing:
        return Refusal(409, "warnings_not_acknowledged", "Acknowledge every licence warning before running.",
                       {"missing": missing})
    res = budget_check(db, q)
    if res["would_exceed"]:
        return _over_budget(db, q, res)
    return _accept(db, auth, q, acknowledged=sorted(set(acknowledged) & codes), via=via, run_id=run_id)


def _replace(db: DB, auth: Any, old: Quote, priced: dict[str, Any] | None = None) -> Quote:
    runs = (old.request or {}).get("runs") or []
    priced = priced or price(db, old.company_id, old.project_id, runs)
    fresh = Quote(company_id=old.company_id, project_id=old.project_id, created_by=auth.user_id,
                  purpose=old.purpose, request=old.request, items=priced["items"], total_usd=priced["total_usd"],
                  gpu_seconds=priced["gpu_seconds"], warnings=priced["warnings"],
                  expires_at=dt.datetime.now(dt.UTC) + EXPIRY, state="open", retry_of=old.retry_of)
    db.add(fresh)
    db.flush()
    old.replaced_by = fresh.id
    return fresh


def require_accepted(db: DB, quote_id: uuid.UUID | None) -> Quote | Refusal:
    """For any path that would start paid work: the accepted quote, or 'quote required'."""
    q = db.get(Quote, quote_id) if quote_id else None
    if q is None or q.state not in ("accepted", "used"):
        return Refusal(409, "quote_required", "Quote required: accept the quote before running.",
                       {"quote_id": str(q.id) if q else None})
    return q
