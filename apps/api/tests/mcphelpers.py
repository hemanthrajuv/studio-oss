# SPDX-License-Identifier: AGPL-3.0-or-later
"""An MCP client (the real SDK) talking to the test app in process over Streamable HTTP."""
import json
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = "http://testserver/api/mcp"


@asynccontextmanager
async def session(value: str | None):
    from studio.main import app
    headers = {"Authorization": f"Bearer {value}"} if value else {}
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver",
                                  headers=headers, timeout=60) as http:
        async with streamable_http_client(URL, http_client=http, terminate_on_close=False) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as s:
                await s.initialize()
                yield s


def run(value: str | None, steps):
    """Open a session with this token and run `steps(session)` (an async function); returns its result."""
    async def main():
        async with session(value) as s:
            return await steps(s)
    return anyio.run(main)


def tools(value: str) -> dict[str, Any]:
    async def steps(s):
        return {t.name: t for t in (await s.list_tools()).tools}
    return run(value, steps)


def call(value: str, name: str, args: dict) -> tuple[bool, dict]:
    """Call one tool: (is_error, {"status": ..., "body": ...})."""
    async def steps(s):
        return await s.call_tool(name, args)
    r = run(value, steps)
    payload = r.structured_content or json.loads(r.content[0].text)
    return bool(r.is_error), payload


def calls(value: str, plan: list[tuple[str, Any]]) -> list[tuple[bool, dict]]:
    """Several calls in one session; an argument may be a function of the earlier results."""
    async def steps(s):
        out = []
        for name, args in plan:
            a = args(out) if callable(args) else args
            r = await s.call_tool(name, a)
            out.append((bool(r.is_error), r.structured_content or json.loads(r.content[0].text)))
        return out
    return run(value, steps)
