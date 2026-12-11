# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire copilot-and-mcp into the app: permissions, the member-removal subscriber, the token, agent-tool and
copilot routes, and the MCP endpoint at /api/mcp. Called from create_app() before agent-security's init."""
from __future__ import annotations

from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.agent.tool_routes import router as agent_router
    from studio.copilot import perms as _copilot_perms  # noqa: F401  (registers copilot.use)
    from studio.copilot.routes import router as copilot_router
    from studio.mcp import server as mcp_server
    from studio.tokens import perms as _token_perms  # noqa: F401  (registers tokens.*, agent.calls.view_all)
    from studio.tokens import scopes as _scopes  # noqa: F401  (installs the token check in allows())
    from studio.tokens import service
    from studio.tokens.bearer import GrantsMiddleware
    from studio.tokens.routes import router as tokens_router

    service.install()
    app.add_middleware(GrantsMiddleware)
    for router in (tokens_router, agent_router, copilot_router):
        app.include_router(router, prefix="/api")
    mcp_server.mount(app)
