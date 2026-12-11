# SPDX-License-Identifier: AGPL-3.0-or-later
"""The in-process dispatcher: an agent's tool call replayed through the real app as the caller.

    result = dispatch(caller, "move_task", {"task_id": ..., "status": "in_review"}, confirmed=True)

Each call:
1. finds the catalogue tool (studio.agent.catalogue) and asks agent-security's policy (`policy.enforce`):
   a refusal is audited there and returned as 403 `refused_policy`; a copilot write is only a proposal
   until the person confirms it (`confirmed=True`);
2. runs `guard.check` (kill switch, rate, and for `approve_quote` the daily spend with the quote's price);
3. sends the HTTP request through the FastAPI app (`httpx.ASGITransport`), so routing, validation, the
   CSRF/Origin checks, `require()`, gates, caps and row-level security all run unchanged. Credentials: MCP
   sends the caller's bearer token; the copilot signs in as the person with a short-lived session made for
   the call (deleted afterwards), carrying its CSRF token. A signed `X-Studio-Agent` header marks the
   request as the agent's, which labels its activity entries;
4. writes one `agent_calls` row through agent-security's `audit.record` (decision `ran`, or `confirmed` for
   a confirmed copilot action) and a `step` span on the current trace;
5. returns the status and body; `for_model()` gives the body cut to 16 KB with a note.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import functools
import json
import time
import uuid
from typing import Any
from urllib.parse import quote as urlquote

import httpx

from studio.agent import audit, catalogue, guard, policy
from studio.projects.errors import ApiError

MODEL_LIMIT = 16 * 1024
BASE_URL = "http://studio.internal"


@dataclasses.dataclass(frozen=True)
class Caller:
    """Who an agent acts for. `via` is copilot or mcp; MCP calls carry the bearer token itself."""
    via: str
    company_id: uuid.UUID
    user_id: uuid.UUID
    token: str | None = None
    token_id: uuid.UUID | None = None
    token_name: str | None = None
    scopes: frozenset[str] = frozenset()
    project_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None

    @property
    def agent(self) -> str:
        return self.via


@dataclasses.dataclass
class Result:
    tool: str
    status: int
    body: Any
    call_id: uuid.UUID | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def for_model(self, limit: int = MODEL_LIMIT) -> str:
        return truncate(json.dumps({"status": self.status, "body": self.body}, default=str), limit)


def truncate(text: str, limit: int = MODEL_LIMIT) -> str:
    raw = text.encode()
    if len(raw) <= limit:
        return text
    note = (f"\n[truncated: the response was {len(raw)} bytes, the first {limit} are shown. "
            "Narrow the read (a single item, a filter) to see the rest.]")
    return raw[: limit - len(note.encode())].decode(errors="ignore") + note


def _app():
    from studio.main import app
    return app


# --- the copilot's short-lived session -----------------------------------------------------------------

@contextlib.contextmanager
def person_session(company_id: uuid.UUID, user_id: uuid.UUID):
    """A session for the person in `company_id`, alive for the dispatch only: (cookie token, CSRF token)."""
    from sqlalchemy import select

    from studio.auth import sessions
    from studio.db import app_session, set_company
    from studio.db.models import Membership
    with app_session() as db, db.begin():
        set_company(db, company_id)
        m = db.scalar(select(Membership).where(Membership.user_id == user_id).order_by(Membership.created_at))
        if m is None:
            raise ApiError(403, "not_a_member", "You are no longer a member of this workspace.")
        token, row = sessions.create(db, user_id, company_id, m.org_id)
        sid, csrf = row.id, row.csrf_token
    try:
        yield token, csrf
    finally:
        with app_session() as db, db.begin():
            sessions.revoke(db, sid)


# --- building and sending the request ------------------------------------------------------------------

def _split(tool: catalogue.Tool, args: dict[str, Any]) -> tuple[str, dict, Any]:
    missing = [p for p in tool.path_params if args.get(p) in (None, "")]
    if missing:
        raise ApiError(422, "missing_argument", f"{tool.name} needs {', '.join(missing)}.", missing=missing)
    path = tool.path
    for p in tool.path_params:
        path = path.replace("{" + p + "}", urlquote(str(args[p]), safe=""))
    query = {k: args[k] for k in tool.query_params if args.get(k) is not None}
    body = None
    if tool.has_body:
        body = {k: args[k] for k in tool.body_params if k in args}
    unknown = sorted(set(args) - set(tool.path_params) - set(tool.query_params) - set(tool.body_params))
    if unknown:
        raise ApiError(422, "unknown_argument", f"{tool.name} has no argument {', '.join(unknown)}.", unknown=unknown)
    return path, query, body


async def _send(caller: Caller, tool: catalogue.Tool, path: str, query: dict, body: Any, ref: str,
                session: tuple[str, str] | None, app) -> tuple[int, Any]:
    from studio.auth.sessions import COOKIE
    from studio.tokens.bearer import AGENT_HEADER, sign_agent
    headers = {AGENT_HEADER: sign_agent(caller.via, ref, caller.user_id), "accept": "application/json"}
    cookies = {}
    if caller.via == "mcp":
        headers["authorization"] = f"Bearer {caller.token}"
    else:
        cookies[COOKIE] = session[0]
        headers["x-csrf-token"] = session[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL,
                                 cookies=cookies, timeout=60) as client:
        r = await client.request(tool.method, path, params=query, headers=headers,
                                 json=body if tool.has_body else None)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"text": r.text[:4000]}


def _refused(tool: str, status: int, error: str, detail: str, **extra) -> Result:
    return Result(tool, status, {"detail": detail, "error": error, **extra})


async def adispatch(caller: Caller, name: str, args: dict[str, Any] | None = None, *, confirmed: bool = False,
                    action_id: uuid.UUID | None = None, app=None) -> Result:
    app = app or _app()
    args = dict(args or {})
    tool = catalogue.get(name, app)
    if tool is None:
        return _refused(name, 404, "unknown_tool", f"There is no tool called {name}.")
    base = dict(company_id=caller.company_id, agent=caller.agent, via=caller.via, tool=name, args=args,
                user_id=caller.user_id, token_id=caller.token_id, job_id=caller.job_id,
                project_id=caller.project_id, proposal_id=action_id)
    decision = policy.enforce(caller.agent, name, tool.kind, company_id=caller.company_id, via=caller.via,
                              scopes=caller.scopes, user_id=caller.user_id, token_id=caller.token_id,
                              job_id=caller.job_id, project_id=caller.project_id, args=args)
    if decision == "refuse":
        needed = "generate" if tool.kind == "spend" else "write"
        return _refused(name, 403, "refused_policy",
                        f"{caller.agent} may not call {name} here" +
                        (f" (the token needs the {needed} scope)." if caller.via == "mcp" else "."),
                        scope=needed if caller.via == "mcp" else None)
    if decision == "propose" and not confirmed and not tool.quote:  # making a quote spends nothing
        return _refused(name, 409, "needs_confirmation", f"{name} changes something: propose it for confirmation.")
    try:
        path, query, body = _split(tool, args)
    except ApiError as e:
        return _refused(name, e.status_code, e.error, str(e.detail), **e.extra)

    with contextlib.ExitStack() as stack:
        session = None
        if caller.via == "copilot":
            try:
                session = stack.enter_context(person_session(caller.company_id, caller.user_id))
            except ApiError as e:
                return _refused(name, e.status_code, e.error, str(e.detail))
        ref = str(action_id or caller.token_id or caller.user_id)
        quote_amount = None
        if tool.kind == "spend" and "quote_id" in args:  # the spend limit needs the quote's price first
            status, q = await _send(caller, catalogue.get("get_quote", app), f"/api/quotes/{urlquote(str(args['quote_id']), safe='')}",
                                    {}, None, ref, session, app)
            if status != 200:
                return Result(name, status, q)
            quote_amount = q.get("total_usd")
            args["amount_usd"] = quote_amount
        try:
            guard.check(caller, caller.agent, name, tool.kind, quote=quote_amount,
                        args={k: v for k, v in args.items()})
        except guard.GuardRefusal as e:
            return _refused(name, e.status_code, e.error, str(e.detail), **e.extra)
        started, t0 = dt.datetime.now(dt.UTC), time.monotonic()
        status, out = await _send(caller, tool, path, query, body, ref, session, app)
    duration = int((time.monotonic() - t0) * 1000)
    from studio.learning import tracer
    trace_id = tracer.current_trace_id()
    reason = None
    if status >= 400:
        reason = str(out.get("error") or out.get("detail") or status) if isinstance(out, dict) else str(status)
    call_id = audit.record(**(base | {"args": args}), decision="confirmed" if confirmed else "ran",
                           status_code=status, duration_ms=duration, trace_id=trace_id, reason=reason)
    tracer.record("step", f"tool {name}", started=started, duration_ms=duration,
                  input=json.dumps(args, default=str), output=truncate(json.dumps(out, default=str)),
                  refs={"tool": name, "via": caller.via, "status": status, "agent_call_id": str(call_id)},
                  error=None if status < 400 else f"HTTP {status}")
    return Result(name, status, out, call_id)


def dispatch(caller: Caller, name: str, args: dict[str, Any] | None = None, **kw) -> Result:
    """`adispatch` from synchronous code: a route running in a worker thread, or a job."""
    import anyio.from_thread
    call = functools.partial(adispatch, caller, name, args, **kw)
    try:
        return anyio.from_thread.run(call)
    except RuntimeError as e:
        if "AnyIO worker thread" not in str(e) and "event loop" not in str(e):
            raise
    return asyncio.run(call())
