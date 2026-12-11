# SPDX-License-Identifier: AGPL-3.0-or-later
"""Limits and the kill switch, checked before every agent model call and tool call.

    guard.check(principal, agent, tool, kind, quote=None)   # raises AgentsPaused, RateLimited, SpendLimited

Kill switch: an `agent_switches` row (agent `*`, a group such as `copilot`, or one agent) paused for the
workspace, or the instance-wide STUDIO_AGENTS_PAUSED (`1`, `all` or `*` for every agent, or a comma list of
groups and agents). Workspace rows are cached for 5 s; `invalidate()` clears a workspace's cache.

Rate: agent actions in the last 60 s for the scope (refusals by a limit do not count). Spend: approved
quote amounts (`approve_quote` rows that ran or were confirmed, `args.amount_usd`) in the last 24 h plus the
new quote. Scopes and defaults when the workspace has no `agent_limits` row:

| scope | applies to | calls/min | USD/day |
|---|---|---|---|
| `token` | an API token (MCP) | 60 | 25 |
| `copilot_user` | one person's copilot | 30 | 25 |
| `agent` | a job agent, per workspace | 120 | none |
"""
from __future__ import annotations

import dataclasses
import math
import os
import threading
import time
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from studio.agent import audit, policy
from studio.db import tenant_session
from studio.llm.base import LLMError
from studio.projects.errors import ApiError

ENV = "STUDIO_AGENTS_PAUSED"
CACHE_SECONDS = 5.0
WINDOW_SECONDS = 60
DEFAULTS: dict[str, tuple[int | None, Decimal | None]] = {
    "token": (60, Decimal("25")),
    "copilot_user": (30, Decimal("25")),
    "agent": (120, None),
}


# --- refusals --------------------------------------------------------------------------------------

class GuardRefusal(ApiError):
    decision = "refused_policy"

    def response_headers(self) -> dict[str, str]:
        return {}


class AgentsPaused(GuardRefusal):
    decision = "paused"

    def __init__(self, agent: str, status_code: int = 503):
        super().__init__(status_code, "agents_paused",
                         f"Agents are paused for this workspace ({agent}). An owner can resume them in "
                         "Settings → Agents & security.", agent=agent)


class RateLimited(GuardRefusal):
    decision = "rate_limited"

    def __init__(self, limit: int, retry_after: int, scope: str):
        super().__init__(429, "rate_limited",
                         f"Too many agent calls: the limit is {limit} a minute. Try again in {retry_after} s.",
                         limit=limit, retry_after=retry_after, scope=scope)
        self.retry_after = retry_after

    def response_headers(self) -> dict[str, str]:
        return {"Retry-After": str(self.retry_after)}


class SpendLimited(GuardRefusal):
    decision = "spend_limited"

    def __init__(self, limit: Decimal, used: Decimal, asked: Decimal, scope: str):
        super().__init__(409, "spend_limited",
                         f"This would pass the daily agent spend limit of {limit:.2f} USD: {used:.2f} USD used "
                         f"today, {asked:.2f} USD asked.",
                         limit=float(limit), used=float(used), asked=float(asked), scope=scope)


class AgentCallRefused(LLMError):
    """A model call the gateway refused before reaching a model. Not retried (a job fails at once)."""
    no_retry = True

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


# --- principal -------------------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Actor:
    """Who an agent acts for. Request principals (studio.deps.Auth) work too: anything with
    company_id, user_id and via; token_id when an API token made the call."""
    company_id: uuid.UUID | str
    user_id: uuid.UUID | str | None = None
    via: str = "job"
    token_id: uuid.UUID | str | None = None
    project_id: uuid.UUID | str | None = None
    job_id: uuid.UUID | str | None = None


def _attr(p: Any, name: str):
    return getattr(p, name, None)


def scope_of(principal: Any, agent: str) -> tuple[str, str]:
    token = _attr(principal, "token_id")
    if token is not None:
        return "token", str(token)
    if agent == "copilot":
        return "copilot_user", str(_attr(principal, "user_id"))
    return "agent", agent


# --- kill switch -----------------------------------------------------------------------------------

_cache: dict[str, tuple[float, frozenset[str]]] = {}
_cache_lock = threading.Lock()


def invalidate(company_id: uuid.UUID | str | None = None) -> None:
    with _cache_lock:
        if company_id is None:
            _cache.clear()
        else:
            _cache.pop(str(company_id), None)


def _env_paused() -> frozenset[str]:
    raw = os.environ.get(ENV, "").strip()
    if not raw or raw.lower() in ("0", "false", "no", "off"):
        return frozenset()
    if raw.lower() in ("1", "true", "yes", "on", "all", "*"):
        return frozenset({"*"})
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


def _workspace_paused(company_id: uuid.UUID | str) -> frozenset[str]:
    key = str(company_id)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    with tenant_session(company_id) as db:
        names = frozenset(db.execute(text("select agent from agent_switches where paused")).scalars())
    with _cache_lock:
        _cache[key] = (now, names)
    return names


def paused_by(company_id: uuid.UUID | str, agent: str) -> str | None:
    """What pauses `agent` here: `instance` (the environment variable), `workspace`, or None."""
    p = policy.POLICIES.get(agent)
    names = {"*", agent} | ({p.group} if p else set())
    if names & _env_paused():
        return "instance"
    if names & _workspace_paused(company_id):
        return "workspace"
    return None


# --- limits ----------------------------------------------------------------------------------------

def limits_for(db, scope: str, ref: str) -> tuple[int | None, Decimal | None]:
    row = db.execute(text("select calls_per_minute, spend_usd_per_day from agent_limits "
                          "where scope = :s and ref = :r"), {"s": scope, "r": ref}).first()
    if row is None:
        return DEFAULTS[scope]
    return row[0], (Decimal(row[1]) if row[1] is not None else None)


def _filter(scope: str, ref: str) -> str:
    return {"token": "token_id = cast(:ref as uuid)",
            "copilot_user": "agent = 'copilot' and user_id = cast(:ref as uuid)",
            "agent": "agent = :ref and token_id is null"}[scope]


def calls_in_window(db, scope: str, ref: str) -> tuple[int, float | None]:
    """(count, seconds since the oldest counted call) over the last minute."""
    row = db.execute(text(
        f"select count(*), extract(epoch from now() - min(at)) from agent_calls "
        f"where {_filter(scope, ref)} and at > now() - make_interval(secs => :w) "
        f"and decision not in ('rate_limited', 'spend_limited', 'paused')"),
        {"ref": ref, "w": WINDOW_SECONDS}).first()
    return int(row[0]), (float(row[1]) if row[1] is not None else None)


def spend_today(db, scope: str, ref: str) -> Decimal:
    v = db.execute(text(
        f"select coalesce(sum((args->>'amount_usd')::numeric), 0) from agent_calls "
        f"where {_filter(scope, ref)} and tool = 'approve_quote' and decision in ('ran', 'confirmed') "
        f"and at > now() - interval '24 hours'"), {"ref": ref}).scalar()
    return Decimal(v or 0)


def _amount(quote: Any) -> Decimal | None:
    if quote is None:
        return None
    if isinstance(quote, (int, float, Decimal, str)):
        return Decimal(str(quote))
    for name in ("total_usd", "amount_usd"):
        v = getattr(quote, name, None) if not isinstance(quote, dict) else quote.get(name)
        if v is not None:
            return Decimal(str(v))
    raise ValueError("a quote needs total_usd or amount_usd")


# --- the check -------------------------------------------------------------------------------------

def check(principal: Any, agent: str, tool: str | None = None, kind: str = "read", quote: Any = None,
          args: dict | None = None) -> None:
    """Refuse (and audit) when `agent` is paused, over its rate, or the quote would pass its daily spend."""
    company_id = _attr(principal, "company_id")
    via = _attr(principal, "via") or "job"
    via = via if via in audit.VIAS else "inline"
    base = dict(company_id=company_id, agent=agent, via=via, tool=tool, args=args or {},
                user_id=_attr(principal, "user_id"), token_id=_attr(principal, "token_id"),
                job_id=_attr(principal, "job_id"), project_id=_attr(principal, "project_id"))
    who = paused_by(company_id, agent)
    if who:
        refusal: GuardRefusal = AgentsPaused(agent)
        audit.record(**base, decision="paused", reason=f"paused ({who})", status_code=refusal.status_code)
        raise refusal
    scope, ref = scope_of(principal, agent)
    with tenant_session(company_id) as db:
        per_minute, per_day = limits_for(db, scope, ref)
        count, age = calls_in_window(db, scope, ref)
        asked = _amount(quote)
        used = spend_today(db, scope, ref) if asked is not None and per_day is not None else None
    if per_minute is not None and count >= per_minute:
        retry = max(1, math.ceil(WINDOW_SECONDS - (age or 0)))
        refusal = RateLimited(per_minute, retry, scope)
        audit.record(**base, decision="rate_limited", reason=f"{count} calls in a minute, limit {per_minute}",
                     status_code=429)
        raise refusal
    if asked is not None and per_day is not None and used is not None and used + asked > per_day:
        refusal = SpendLimited(per_day, used, asked, scope)
        audit.record(**base, decision="spend_limited",
                     reason=f"limit {per_day} USD, used {used} USD, asked {asked} USD", status_code=409)
        raise refusal


def check_enqueue(company_id: uuid.UUID | str, kind: str, user_id=None, project_id=None) -> None:
    """Refuse queueing an agent job while its agent is paused (409 `agents_paused`)."""
    agent = policy.agent_of_job(kind)
    if agent is None:
        return
    who = paused_by(company_id, agent)
    if who:
        audit.record(company_id=company_id, agent=agent, via="job", decision="paused", tool=None,
                     args={"job_kind": kind}, reason=f"enqueue refused, paused ({who})", user_id=user_id,
                     project_id=project_id, status_code=409)
        raise AgentsPaused(agent, status_code=409)


def install(app) -> None:
    """The handler that renders guard refusals with their headers (Retry-After)."""
    from fastapi import Request
    from fastapi.responses import JSONResponse

    @app.exception_handler(GuardRefusal)
    def _refused(request: Request, exc: GuardRefusal) -> JSONResponse:
        return JSONResponse({"detail": exc.detail, "error": exc.error, **exc.extra},
                            status_code=exc.status_code, headers=exc.response_headers())
