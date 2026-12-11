# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent tool catalogue and the record of agent calls (copilot-and-mcp).

GET /agent/tools                    signed in or token: the tools this caller's agent may use, with how
                                    (`run` now, or `propose` for the person to confirm)
GET /agent/calls?via&token_id       own copilot and MCP calls; everyone's with agent.calls.view_all
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from studio.agent import catalogue, policy
from studio.agent.models import AgentCall
from studio.deps import AuthDep, DBDep
from studio.people.permissions import allows
from studio.tokens.bearer import token_open
from studio.tokens.perms import AGENT_CALLS_VIEW_ALL

router = APIRouter(tags=["agent"])


class AgentToolOut(BaseModel):
    name: str
    kind: str
    summary: str
    method: str
    path: str
    description: str
    quote: bool
    decision: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None


class AgentCallOut(BaseModel):
    id: uuid.UUID
    agent: str
    via: str
    user_id: uuid.UUID | None
    token_id: uuid.UUID | None
    tool: str | None
    decision: str
    reason: str | None
    status_code: int | None
    duration_ms: int | None
    at: dt.datetime


@router.get("/agent/tools")
@token_open
def list_tools(auth: AuthDep) -> list[AgentToolOut]:
    """The agent tools: public API operations tagged `x-agent-tool`, as this caller's agent may use them."""
    agent = "mcp" if auth.token_id is not None else "copilot"
    out = []
    for t in catalogue.tools().values():
        decision = policy.authorize(agent, t.name, t.kind, auth.scopes)
        if decision != "refuse":
            out.append(AgentToolOut(**{k: v for k, v in t.public().items()}, decision=decision))
    return out


@router.get("/agent/calls")
def list_calls(auth: AuthDep, db: DBDep, via: Annotated[str | None, Query(pattern="^(copilot|mcp)$")] = None,
               token_id: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[AgentCallOut]:
    """Copilot and MCP calls, newest first: your own, or everyone's with agent.calls.view_all."""
    q = select(AgentCall).where(AgentCall.via.in_((via,) if via else ("copilot", "mcp")))
    if not allows(auth.role, AGENT_CALLS_VIEW_ALL):
        q = q.where(AgentCall.user_id == auth.user.id)
    if token_id is not None:
        q = q.where(AgentCall.token_id == token_id)
    rows = db.scalars(q.order_by(AgentCall.at.desc()).limit(limit))
    return [AgentCallOut(id=r.id, agent=r.agent, via=r.via, user_id=r.user_id, token_id=r.token_id, tool=r.tool,
                    decision=r.decision, reason=r.reason, status_code=r.status_code, duration_ms=r.duration_ms,
                    at=r.at) for r in rows]
