# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cross-site request forgery protection for unsafe methods (POST, PUT, PATCH, DELETE).

1. An Origin header, when present, must be the app's own origin (STUDIO_APP_ORIGIN, comma-separated
   for several) or the origin this request was addressed to. Anything else is refused with 403.
2. A request that carries the session cookie must carry X-CSRF-Token. Its value is compared with
   the session's token in `studio.deps.current_auth`, which already loads the session.
Sign-up and sign-in are exempt from (2): there is no token before a session exists. SameSite=Lax
cookies and the Origin check cover them.
"""
from __future__ import annotations

import json

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from studio.auth.sessions import COOKIE

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
TOKEN_EXEMPT = {"/api/auth/signup", "/api/auth/signin"}


def _cookies(headers: Headers) -> set[str]:
    names = set()
    for part in headers.get("cookie", "").split(";"):
        name = part.split("=", 1)[0].strip()
        if name:
            names.add(name)
    return names


class CSRFMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: list[str]):
        self.app = app
        self.allowed = {o.rstrip("/") for o in allowed_origins if o}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in UNSAFE:
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            if origin is not None:
                own = f"{scope.get('scheme', 'http')}://{headers.get('host', '')}"
                if origin.rstrip("/") not in self.allowed | {own}:
                    return await _refuse(send, "Request refused: it came from another site.")
            if (scope["path"] not in TOKEN_EXEMPT and COOKIE in _cookies(headers)
                    and not headers.get("x-csrf-token")):
                return await _refuse(send, "Missing or invalid CSRF token.")
        await self.app(scope, receive, send)


async def _refuse(send: Send, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": 403,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class BodyLimitMiddleware:
    """Refuse a request whose declared body is larger than `limit` before reading any of it.

    The upload route still counts the bytes it receives (a body without Content-Length)."""

    def __init__(self, app: ASGIApp, limit: int):
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            length = Headers(scope=scope).get("content-length")
            if length and length.isdigit() and int(length) > self.limit:
                body = json.dumps({"detail": "The request is too large."}).encode()
                await send({"type": "http.response.start", "status": 413,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
