# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bearer authentication and the signed agent header.

Bearer tokens (studio.deps.current_auth calls `authenticate` when a request carries one):
- only `Authorization: Bearer <token>`; a token in a cookie or the query string is never read;
- a request carrying both a session cookie and a bearer token is refused with 400;
- the token is found through `api_token_lookup(hash)` (live tokens only) and its hash compared in constant
  time; the owner must still be a member of the token's workspace, and their role is read now;
- no CSRF token is asked for (no cookie is read for the request); the Origin check still applies;
- default deny: a route that names no permission is refused to tokens unless marked `token_open`;
- agent-security's `guard.check` runs for every token request (kill switch, per-token rate); requests not
  dispatched by an agent are written to `agent_calls` here, dispatched ones by the dispatcher;
- `last_used_at` is written at most once a minute.

The agent header `X-Studio-Agent: via=<copilot|mcp>;ref=<id>;user=<uuid>;exp=<epoch>;sig=<hmac>` is added
by the in-process dispatcher (studio.agent.dispatch) and signed with STUDIO_SECRET_KEY. A valid header for
the request's own person sets `auth.agent`; anything unsigned, expired, forged or for someone else is ignored.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import time
import uuid
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB

from studio.auth.sessions import COOKIE
from studio.config import get_settings
from studio.db import set_company
from studio.db.models import Membership, User
from studio.tokens import service

AGENT_HEADER = "x-studio-agent"
AGENT_TTL = 300
TOUCH_EVERY = dt.timedelta(minutes=1)
VIAS = ("copilot", "mcp")


class BadRequest(HTTPException):
    pass


# --- the agent header ----------------------------------------------------------------------------------

def _mac(payload: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"studio-agent:{payload}".encode(), hashlib.sha256).hexdigest()


def sign_agent(via: str, ref: Any, user_id: Any, ttl: int = AGENT_TTL) -> str:
    if via not in VIAS:
        raise ValueError(f"unknown agent via {via!r}")
    payload = f"via={via};ref={ref};user={user_id};exp={int(time.time()) + ttl}"
    return f"{payload};sig={_mac(payload)}"


def verify_agent(value: str | None, user_id: Any) -> tuple[str, str] | None:
    """(via, ref) of a valid header for `user_id`, else None."""
    if not value or ";sig=" not in value:
        return None
    payload, sig = value.rsplit(";sig=", 1)
    if not hmac.compare_digest(sig.encode(), _mac(payload).encode()):
        return None
    try:
        fields = dict(part.split("=", 1) for part in payload.split(";"))
        exp = int(fields["exp"])
    except (ValueError, KeyError):
        return None
    if exp < time.time() or fields.get("via") not in VIAS or fields.get("user") != str(user_id):
        return None
    return fields["via"], fields.get("ref", "")


def apply_agent(request: Request, auth) -> None:
    """Mark the principal as acting through an agent when the request carries a valid agent header."""
    found = verify_agent(request.headers.get(AGENT_HEADER), auth.user.id)
    if found is None:
        return
    via, ref = found
    if via == "mcp" and (auth.token_id is None or ref != str(auth.token_id)):
        return
    if via == "copilot" and auth.token_id is not None:
        return
    auth.agent, auth.agent_ref = via, ref


def agent_label(principal: Any) -> str | None:
    """The activity log's words for an agent action: "via copilot" or "via MCP (<token name>)"."""
    agent = getattr(principal, "agent", None)
    if agent == "copilot":
        return "via copilot"
    if agent == "mcp":
        return f"via MCP ({getattr(principal, 'token_name', None) or 'token'})"
    return None


# --- routes open to tokens -------------------------------------------------------------------------------

def token_open(fn):
    """Mark a route that names no permission as usable with a token (e.g. /agent/tools)."""
    fn.__token_open__ = True
    return fn


_route_perms: dict[int, tuple[str, ...]] = {}


def route_permissions(route) -> tuple[str, ...]:
    """Permissions named by `require()` anywhere in a route's dependency tree."""
    key = id(route)
    if key not in _route_perms:
        found: list[str] = []

        def walk(dep):
            perm = getattr(dep.call, "permission", None)
            if isinstance(perm, str):
                found.append(perm)
            for d in dep.dependencies:
                walk(d)
        dependant = getattr(route, "dependant", None)
        if dependant is not None:
            walk(dependant)
        _route_perms[key] = tuple(found)
    return _route_perms[key]


def _route_open(request: Request, auth) -> bool:
    """Whether a token may reach this route: it names a permission (require() then checks the scope), it is
    marked `token_open`, or it is a read agent tool that names none (e.g. pack search: the read scope)."""
    route = request.scope.get("route")
    if route is None:
        return False
    tag = (getattr(route, "openapi_extra", None) or {}).get("x-agent-tool") or {}
    token_open = getattr(getattr(route, "endpoint", None), "__token_open__", False)
    if auth.token_project_id is not None and not tag and not token_open \
            and "{project_id}" not in getattr(route, "path", ""):
        # A project-bound token reaches the agent tools and routes under /projects/{project_id}, each of which
        # resolves its project (404 elsewhere); other routes (traces, my tasks, spend...) span projects or
        # items whose project it would not check, so they are closed to it.
        from studio.projects.errors import ApiError
        raise ApiError(403, "project_bound", "This API token is bound to one project; use the agent tools.")
    if route_permissions(route) or token_open:
        return True
    if tag.get("kind") == "read":
        if "read" not in auth.scopes:
            from studio.projects.errors import ApiError
            raise ApiError(403, "missing_scope", "This token doesn't have the read scope needed for this.",
                           scope="read")
        return True
    return False


# --- bearer authentication -------------------------------------------------------------------------------

def bearer_value(request: Request) -> str | None:
    raw = request.headers.get("authorization")
    if not raw:
        return None
    kind, _, value = raw.partition(" ")
    if kind.lower() != "bearer":
        return None
    return value.strip() or None


def unauthorized(detail: str = "Invalid, expired or revoked API token.") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


def lookup(db: DB, value: str):
    """The live token row for a value (via the SECURITY DEFINER lookup), or None."""
    if not service.looks_like_token(value):
        return None
    digest = service.hash_value(value)
    row = db.execute(text("select * from api_token_lookup(:h)"), {"h": digest}).first()
    if row is None or not hmac.compare_digest(bytes(row.token_hash), digest):
        return None
    return row


def principal_for(db: DB, value: str):
    """An Auth for a token value, with its company set for the transaction; raises 401."""
    from studio.deps import Auth
    row = lookup(db, value)
    if row is None:
        raise unauthorized()
    set_company(db, row.company_id)
    m = db.scalar(select(Membership).where(Membership.user_id == row.user_id)
                  .order_by(Membership.created_at).limit(1))
    user = db.get(User, row.user_id)
    if m is None or user is None:
        raise unauthorized("This token's owner is no longer a member of the workspace.")
    now = service.now()
    if row.last_used_at is None or now - row.last_used_at >= TOUCH_EVERY:
        db.execute(text("update api_tokens set last_used_at = now() where id = :i"), {"i": row.id})
    scopes = frozenset(row.scopes or ())
    narrow(scopes)
    return Auth(user=user, session=None, company_id=m.company_id, org_id=m.org_id, role=m.role, via="token",
                token_id=row.id, scopes=scopes, token_project_id=row.project_id, token_name=row.name)


def narrow(scopes: frozenset[str]) -> None:
    """From here on in this request, allows() also needs the token's scopes (see people.permissions)."""
    from studio.people.permissions import REQUEST_GRANTS
    grants = REQUEST_GRANTS.get()
    if grants is None:  # outside GrantsMiddleware (a direct call): narrow this context
        REQUEST_GRANTS.set({"scopes": scopes})
    else:
        grants["scopes"] = scopes


class GrantsMiddleware:
    """Gives every HTTP request a fresh grants holder. Bearer authentication runs in a worker thread with a
    copy of the context, so it fills in the shared holder rather than setting the variable."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from studio.people.permissions import REQUEST_GRANTS
        reset = REQUEST_GRANTS.set({"scopes": None})
        try:
            await self.app(scope, receive, send)
        finally:
            REQUEST_GRANTS.reset(reset)


def actor(auth) -> Any:
    from studio.agent.guard import Actor
    return Actor(company_id=auth.company_id, user_id=auth.user.id, via="mcp", token_id=auth.token_id,
                 project_id=auth.token_project_id)


def authenticate(request: Request, db: DB):
    """The principal of a bearer request (see the module docstring)."""
    value = bearer_value(request)
    if value is None:
        raise unauthorized()
    if COOKIE in request.cookies:
        raise BadRequest(status.HTTP_400_BAD_REQUEST,
                         "Send either a session cookie or an API token, not both.")
    auth = principal_for(db, value)
    apply_agent(request, auth)
    if not _route_open(request, auth):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "API tokens can't use this endpoint.")
    if auth.agent is None:  # a direct API call with the token; dispatched calls are guarded by the dispatcher
        from studio.agent import audit, guard
        route = request.scope.get("route")
        tool = f"{request.method} {getattr(route, 'path', request.url.path)}"
        kind = "read" if request.method in ("GET", "HEAD", "OPTIONS") else "write"
        guard.check(actor(auth), "mcp", tool, kind)
        audit.record(company_id=auth.company_id, agent="mcp", via="mcp", decision="ran", tool=tool,
                     args={}, user_id=auth.user.id, token_id=auth.token_id, project_id=auth.token_project_id)
    return auth


def project_allowed(auth, project_id: uuid.UUID) -> bool:
    """A project-bound token may reach only its project."""
    bound = getattr(auth, "token_project_id", None)
    return bound is None or bound == project_id
