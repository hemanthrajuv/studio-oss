# SPDX-License-Identifier: AGPL-3.0-or-later
"""The MCP server at /api/mcp: Streamable HTTP (stateless, JSON responses), bearer tokens only.

- Authentication: the request's `Authorization: Bearer` token (studio.tokens.bearer); none, unknown,
  expired or revoked → 401 before any MCP message is read; a session cookie with it → 400.
- Tools: the agent tool catalogue (studio.agent.catalogue) that the token's scopes allow (agent-security
  `policy.authorize("mcp", ...)`), with `policy.mcp_annotations(kind)`: reads are read-only, approvals,
  rejections and spending are destructive, so the person's MCP client asks before calling them.
- Calls: every tool call goes through the dispatcher (policy.enforce, guard.check, audit.record, then the
  real API as the token's owner). A tool that makes a quote returns the quote and runs nothing; only
  `approve_quote` (kind spend, needs the generate scope) starts paid work. Errors carry the API's status
  and body (`is_error`).
Each HTTP request gets a fresh stateless session manager, so nothing outlives the request.
"""
from __future__ import annotations

import contextvars
import json

import anyio
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from studio import __version__
from studio.agent import catalogue, policy
from studio.agent.dispatch import Caller, adispatch

PATH = "/api/mcp"
_caller: contextvars.ContextVar[Caller | None] = contextvars.ContextVar("studio_mcp_caller", default=None)


def _tool(t: catalogue.Tool) -> types.Tool:
    hints = policy.mcp_annotations(t.kind)
    desc = t.summary + (" Returns a quote and runs nothing; approve_quote starts the work." if t.quote else "")
    if t.description:
        desc += "\n\n" + t.description.strip()
    return types.Tool(name=t.name, description=desc, input_schema=t.input_schema,
                      annotations=types.ToolAnnotations(title=t.summary, read_only_hint=hints["readOnlyHint"],
                                                        destructive_hint=hints["destructiveHint"],
                                                        idempotent_hint=t.kind == "read", open_world_hint=False))


def usable(caller: Caller) -> list[catalogue.Tool]:
    return [t for t in catalogue.tools().values() if policy.authorize("mcp", t.name, t.kind, caller.scopes) != "refuse"]


async def list_tools(ctx, params) -> types.ListToolsResult:
    caller = _caller.get()
    return types.ListToolsResult(tools=[_tool(t) for t in usable(caller)] if caller else [])


async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    caller = _caller.get()
    if caller is None:
        return types.CallToolResult(content=[types.TextContent(text='{"status": 401}')], is_error=True)
    r = await adispatch(caller, params.name, dict(params.arguments or {}))
    payload = {"status": r.status, "body": r.body}
    return types.CallToolResult(content=[types.TextContent(text=json.dumps(payload, default=str))],
                                structured_content=json.loads(json.dumps(payload, default=str)),
                                is_error=not r.ok)


server = Server("studio", version=__version__, instructions=(
    "Studio, an AI film production app. Tools are Studio's public API, acting as the token's owner with the "
    "token's scopes. Spending tools return a quote; nothing paid runs until approve_quote is called with it, "
    "so ask the person before approving."), on_list_tools=list_tools, on_call_tool=call_tool)

SECURITY = TransportSecuritySettings(enable_dns_rebinding_protection=False)  # bearer-only; Origin checked by CSRF


def _authenticate(value: str) -> Caller:
    from studio.db import app_session
    from studio.tokens import bearer
    with app_session() as db, db.begin():
        auth = bearer.principal_for(db, value)
        return Caller(via="mcp", company_id=auth.company_id, user_id=auth.user.id, token=value,
                      token_id=auth.token_id, token_name=auth.token_name, scopes=auth.scopes,
                      project_id=auth.token_project_id)


class McpEndpoint:
    """The ASGI endpoint: authenticate the bearer token, then serve one stateless MCP request."""

    async def __call__(self, scope, receive, send) -> None:
        from fastapi import HTTPException

        from studio.auth.sessions import COOKIE
        from studio.tokens import bearer
        request = Request(scope)
        value = bearer.bearer_value(request)  # type: ignore[arg-type]
        if value is None:
            return await JSONResponse({"detail": "Send an API token: Authorization: Bearer <token>."},
                                      status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        if COOKIE in request.cookies:
            return await JSONResponse({"detail": "Send either a session cookie or an API token, not both."},
                                      status_code=400)(scope, receive, send)
        try:
            caller = await anyio.to_thread.run_sync(_authenticate, value)
        except HTTPException as e:
            return await JSONResponse({"detail": e.detail}, status_code=e.status_code,
                                      headers=e.headers)(scope, receive, send)
        token = _caller.set(caller)
        try:
            mgr = StreamableHTTPSessionManager(server, json_response=True, stateless=True, security_settings=SECURITY)
            async with mgr.run():
                await mgr.handle_request(scope, receive, send)
        finally:
            _caller.reset(token)


def mount(app) -> None:
    app.add_route(PATH, McpEndpoint(), methods=["GET", "POST", "DELETE"], include_in_schema=False)
