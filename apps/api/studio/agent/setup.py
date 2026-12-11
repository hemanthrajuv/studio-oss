# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire agent-security into the app: permissions, routes, guard refusals, request secrets and redaction.

Called last in create_app(), so the error handlers registered before it are wrapped to redact secrets.
"""
from __future__ import annotations

from fastapi import FastAPI


class RequestSecretsMiddleware:
    """Registers the request's session cookie and bearer token as secrets for the request's duration, so
    they are refused in prompts and redacted from anything written while serving it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from http.cookies import SimpleCookie

        from studio import secrets
        from studio.auth.sessions import COOKIE
        pairs = []
        for name, value in scope.get("headers") or ():
            if name == b"cookie":
                c = SimpleCookie()
                try:
                    c.load(value.decode("latin-1"))
                except Exception:  # noqa: BLE001 - a malformed cookie header carries no session
                    continue
                if COOKIE in c:
                    pairs.append((c[COOKIE].value, "session"))
            elif name == b"authorization":
                v = value.decode("latin-1")
                if v.lower().startswith("bearer "):
                    pairs.append((v[7:].strip(), "bearer_token"))
        token = secrets.request_values(pairs)
        try:
            return await self.app(scope, receive, send)
        finally:
            secrets.reset_request(token)


def _redacting(handler):
    """Wrap an exception handler so the error's detail and extra fields are redacted first."""
    import inspect

    from studio import secrets

    def clean(exc):
        if isinstance(getattr(exc, "detail", None), (str, dict, list)):
            exc.detail = secrets.redact(exc.detail)
        if isinstance(getattr(exc, "extra", None), dict):
            exc.extra = secrets.redact(exc.extra)
        if hasattr(exc, "_errors"):  # RequestValidationError echoes the input
            exc._errors = secrets.redact(exc._errors)

    if inspect.iscoroutinefunction(handler):
        async def ahandle(request, exc):
            clean(exc)
            return await handler(request, exc)
        return ahandle

    def handle(request, exc):
        clean(exc)
        return handler(request, exc)
    return handle


def init(app: FastAPI) -> None:
    from fastapi.exceptions import RequestValidationError
    from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from studio import secrets
    from studio.agent import guard, perms  # noqa: F401  (perms registers the permissions)
    from studio.agent.routes import router

    secrets.load_startup()  # also installs log redaction
    app.include_router(router, prefix="/api")
    guard.install(app)
    app.exception_handlers.setdefault(StarletteHTTPException, http_exception_handler)
    app.exception_handlers.setdefault(RequestValidationError, request_validation_exception_handler)
    for exc_class, handler in list(app.exception_handlers.items()):
        if isinstance(exc_class, type):
            app.exception_handlers[exc_class] = _redacting(handler)
    app.add_middleware(RequestSecretsMiddleware)
