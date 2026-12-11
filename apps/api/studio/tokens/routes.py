# SPDX-License-Identifier: AGPL-3.0-or-later
"""API token routes (design: "Endpoints and permissions").

GET  /tokens                own tokens (tokens.manage); `?all=true` every member's (tokens.admin)
POST /tokens                create: the value is in this response only, with the connect snippets
POST /tokens/{id}/revoke    own token (tokens.manage) or any token (tokens.admin)
GET  /tokens/whoami         bearer token only: owner, workspace, scopes, project and tool count

Managing tokens needs a browser session: these permissions are never granted to a token (TOKEN_DENIED).
"""
from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from studio.config import get_settings
from studio.db.models import Company, Project, User
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.people.permissions import allows
from studio.tokens import bearer, perms, service
from studio.tokens.models import ApiToken
from studio.tokens.scopes import SCOPES

router = APIRouter(tags=["tokens"])

Manage = Annotated[Auth, Depends(require(perms.TOKENS_MANAGE, project_param=None))]


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(min_length=1, description="Any of read, write, generate, review.")
    project_id: uuid.UUID | None = Field(default=None, description="Bind the token to this project only.")
    expires_at: dt.datetime | None = None

    @field_validator("scopes")
    @classmethod
    def known(cls, v: list[str]) -> list[str]:
        bad = [s for s in v if s not in SCOPES]
        if bad:
            raise ValueError(f"unknown scope {', '.join(bad)} (scopes: {', '.join(SCOPES)})")
        return v

    @field_validator("expires_at")
    @classmethod
    def future(cls, v: dt.datetime | None) -> dt.datetime | None:
        if v is not None:
            if v.tzinfo is None:
                v = v.replace(tzinfo=dt.UTC)
            if v <= dt.datetime.now(dt.UTC):
                raise ValueError("the expiry must be in the future")
        return v


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    project_id: uuid.UUID | None
    project_title: str | None
    user_id: uuid.UUID
    owner_name: str | None
    created_at: dt.datetime
    last_used_at: dt.datetime | None
    expires_at: dt.datetime | None
    revoked_at: dt.datetime | None
    state: str = Field(description="active, expired or revoked")


class TokenSnippets(BaseModel):
    mcp_url: str
    claude_code: str = Field(description="The Claude Code command that adds this Studio as an MCP server.")
    claude_desktop: str = Field(description="The Claude Desktop config block (JSON).")


class TokenCreated(BaseModel):
    token: TokenOut
    value: str = Field(description="The token itself. Shown only in this response.")
    snippets: TokenSnippets


class TokenWhoAmI(BaseModel):
    token_id: uuid.UUID
    token_name: str
    owner: dict
    workspace: dict
    role: str
    scopes: list[str]
    project: dict | None
    tool_count: int


def mcp_url() -> str:
    return get_settings().app_origin.split(",")[0].rstrip("/") + "/api/mcp"


def snippets(value: str) -> TokenSnippets:
    url = mcp_url()
    code = f'claude mcp add --transport http studio {url} --header "Authorization: Bearer {value}"'
    desktop = json.dumps({"mcpServers": {"studio": {"type": "http", "url": url,
                                                     "headers": {"Authorization": f"Bearer {value}"}}}}, indent=2)
    return TokenSnippets(mcp_url=url, claude_code=code, claude_desktop=desktop)


def token_out(db, t: ApiToken) -> TokenOut:
    owner = db.get(User, t.user_id)
    project = db.get(Project, t.project_id) if t.project_id else None
    return TokenOut(id=t.id, name=t.name, prefix=t.prefix, scopes=list(t.scopes), project_id=t.project_id,
                    project_title=project.title if project else None, user_id=t.user_id,
                    owner_name=owner.name if owner else None, created_at=t.created_at, last_used_at=t.last_used_at,
                    expires_at=t.expires_at, revoked_at=t.revoked_at, state=service.state(t))


@router.get("/tokens")
def list_tokens(auth: Manage, db: DBDep, all: Annotated[bool, Query()] = False) -> list[TokenOut]:
    """Your API tokens; with `all=true`, every member's (workspace owners)."""
    if all and not allows(auth.role, perms.TOKENS_ADMIN):
        from studio.deps import Forbidden
        raise Forbidden(perms.TOKENS_ADMIN)
    return [token_out(db, t) for t in service.visible(db, auth.user.id, everyone=all)]


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
def create_token(body: TokenIn, auth: Manage, db: DBDep) -> TokenCreated:
    """Create a token. Its value is returned here once and never again; store it in Claude now."""
    if body.project_id is not None:
        load_project(db, auth, body.project_id)  # only a project the person can see (404 otherwise)
    row, value = service.create(db, company_id=auth.company_id, user_id=auth.user.id, name=body.name,
                                scopes=body.scopes, project_id=body.project_id, expires_at=body.expires_at)
    return TokenCreated(token=token_out(db, row), value=value, snippets=snippets(value))


@router.post("/tokens/{token_id}/revoke")
def revoke_token(token_id: uuid.UUID, auth: Manage, db: DBDep) -> TokenOut:
    """Revoke a token: its next request answers 401. Owners may revoke any member's token."""
    t = db.get(ApiToken, token_id)
    if t is None or (t.user_id != auth.user.id and not allows(auth.role, perms.TOKENS_ADMIN)):
        raise not_found("No such token.")
    return token_out(db, service.revoke(db, t, auth.user.id))


@router.get("/tokens/whoami")
def whoami(request: Request, db: DBDep) -> TokenWhoAmI:
    """The connection test: who a bearer token acts as, where, with which scopes and how many tools."""
    value = bearer.bearer_value(request)
    if value is None:
        raise bearer.unauthorized("Send the token in the Authorization header: Bearer <token>.")
    if bearer.COOKIE in request.cookies:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Send either a session cookie or an API token, not both.")
    auth = bearer.principal_for(db, value)
    from studio.agent import audit, catalogue, guard
    guard.check(bearer.actor(auth), "mcp", "whoami", "read")
    audit.record(company_id=auth.company_id, agent="mcp", via="mcp", decision="ran", tool="whoami", args={},
                 user_id=auth.user.id, token_id=auth.token_id, project_id=auth.token_project_id, status_code=200)
    company = db.get(Company, auth.company_id)
    project = db.get(Project, auth.token_project_id) if auth.token_project_id else None
    return TokenWhoAmI(token_id=auth.token_id, token_name=auth.token_name or "", role=auth.role or "",
                  owner={"id": str(auth.user.id), "name": auth.user.name, "email": auth.user.email},
                  workspace={"id": str(auth.company_id), "name": getattr(company, "name", None)},
                  scopes=sorted(auth.scopes, key=SCOPES.index),
                  project={"id": str(project.id), "title": project.title} if project else None,
                  tool_count=len(usable_tools(auth)))


def usable_tools(auth: Auth) -> list:
    """Catalogue tools this principal's agent may call (MCP: by the token's scopes)."""
    from studio.agent import catalogue, policy
    agent = "mcp" if auth.token_id is not None else "copilot"
    return [t for t in catalogue.tools().values()
            if policy.authorize(agent, t.name, t.kind, auth.scopes) != "refuse"]


