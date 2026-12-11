# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agents & security endpoints (design: "Endpoints (under /api) and permissions").

| Method, path | Permission |
|---|---|
| GET /agents (policies, switch state, limits) | agents.audit.view |
| PUT /agents/switches/{agent} (pause, resume, note) | agents.manage |
| GET, PUT /agents/limits | agents.manage |
| GET, PUT /agents/settings (research domains) | agents.manage |
| GET /agents/calls, GET /agents/calls.csv | agents.audit.view |
| GET /agents/status (is anything paused; for the paused banner) | any workspace member, not client guests |

Everything is the caller's workspace only (RLS). None of these is an agent tool.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from studio.agent import audit, guard, policy
from studio.agent.models import AgentCall, AgentLimit, AgentSettings, AgentSwitch
from studio.agent.perms import AGENTS_AUDIT_VIEW, AGENTS_MANAGE
from studio.deps import DB, Auth, AuthDep, DBDep, require
from studio.people.permissions import Role, role_matches
from studio.projects.errors import ApiError

router = APIRouter(prefix="/agents", tags=["agents"])
AuditView = Annotated[Auth, Depends(require(AGENTS_AUDIT_VIEW, project_param=None))]
Manage = Annotated[Auth, Depends(require(AGENTS_MANAGE, project_param=None))]

SWITCH_NAMES = ("*", *policy.GROUPS)
GROUP_LABELS = {"*": "All agents", "copilot": "Copilot", "mcp": "MCP clients", "research": "Research",
                "writing": "Writing jobs", "judges": "Judges", "workflows": "Workflows"}
DOMAIN = re.compile(r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$")


# --- overview ----------------------------------------------------------------------------------------

class PolicyOut(BaseModel):
    name: str
    group: str
    description: str
    tools: list[str]
    fetch_profiles: list[str]
    model_web_tools: str
    writes: str
    max_steps: int
    paused_by: str | None


class SwitchOut(BaseModel):
    agent: str
    label: str
    paused: bool
    paused_by: str | None  # instance (environment) or workspace
    note: str = ""
    by: uuid.UUID | None = None
    at: dt.datetime | None = None


class LimitRow(BaseModel):
    scope: Literal["token", "copilot_user", "agent"]
    ref: str
    calls_per_minute: int | None
    spend_usd_per_day: Decimal | None
    updated_at: dt.datetime | None = None


class LimitsOut(BaseModel):
    defaults: dict[str, dict[str, Decimal | int | None]]
    rows: list[LimitRow]


class AgentsOut(BaseModel):
    policies: list[PolicyOut]
    switches: list[SwitchOut]
    instance_paused: list[str]
    limits: LimitsOut


def _limits(db: DB) -> LimitsOut:
    rows = db.scalars(select(AgentLimit).order_by(AgentLimit.scope, AgentLimit.ref)).all()
    return LimitsOut(
        defaults={s: {"calls_per_minute": c, "spend_usd_per_day": d} for s, (c, d) in guard.DEFAULTS.items()},
        rows=[LimitRow(scope=r.scope, ref=r.ref, calls_per_minute=r.calls_per_minute,
                       spend_usd_per_day=r.spend_usd_per_day, updated_at=r.updated_at) for r in rows])


def _instance_paused() -> set[str]:
    return set(guard._env_paused())


@router.get("", response_model=AgentsOut)
def overview(auth: AuditView, db: DBDep) -> AgentsOut:
    """Every agent policy with its pause state, the switch per group, and the limits."""
    rows = {s.agent: s for s in db.scalars(select(AgentSwitch)).all()}
    env = _instance_paused()

    def state(name: str, names: set[str]) -> str | None:
        if names & env:
            return "instance"
        if any(rows.get(n) is not None and rows[n].paused for n in names):
            return "workspace"
        return None

    policies = [PolicyOut(name=p.name, group=p.group, description=p.description, tools=list(p.tools),
                          fetch_profiles=list(p.fetch_profiles), model_web_tools=p.model_web_tools,
                          writes=p.writes, max_steps=p.max_steps, paused_by=state(p.name, {"*", p.group, p.name}))
                for p in policy.POLICIES.values()]
    switches = []
    for name in SWITCH_NAMES:
        r = rows.get(name)
        by = state(name, {"*", name})
        switches.append(SwitchOut(agent=name, label=GROUP_LABELS[name], paused=by is not None, paused_by=by,
                                  note=r.note if r else "", by=r.by if r else None, at=r.at if r else None))
    return AgentsOut(policies=policies, switches=switches, instance_paused=sorted(env), limits=_limits(db))


# --- kill switch -------------------------------------------------------------------------------------

class SwitchIn(BaseModel):
    paused: bool
    note: str = Field("", max_length=500)


class StatusOut(BaseModel):
    paused: bool
    groups: list[str]  # paused agents or groups; "*" when every agent is paused
    by: Literal["workspace", "instance"] | None  # instance (environment) wins when both pause something


@router.get("/status", response_model=StatusOut)
def status(auth: AuthDep, db: DBDep) -> StatusOut:
    """Whether agents are paused here, for the banner every member sees. Names and source only: no notes,
    limits or audit rows (those stay behind agents.audit.view)."""
    if auth.company_id is None or role_matches(auth.role, Role.client):
        raise ApiError(403, "forbidden", "Only workspace members can see whether agents are paused.")
    inst = _instance_paused()
    ws = set(db.scalars(select(AgentSwitch.agent).where(AgentSwitch.paused)))
    groups = sorted(inst | ws, key=lambda n: (n != "*", n))
    return StatusOut(paused=bool(groups), groups=groups,
                     by="instance" if inst else ("workspace" if ws else None))


@router.put("/switches/{agent}", response_model=SwitchOut)
def set_switch(agent: str, body: SwitchIn, auth: Manage, db: DBDep) -> SwitchOut:
    """Pause or resume all agents (`*`), a group (copilot, mcp, research, writing, judges, workflows) or
    one agent for this workspace. Takes effect before each agent's next model or tool call."""
    if agent not in SWITCH_NAMES and agent not in policy.POLICIES:
        raise ApiError(404, "unknown_agent", f"There is no agent or agent group called {agent!r}.")
    stmt = insert(AgentSwitch).values(company_id=auth.company_id, agent=agent, paused=body.paused,
                                      note=body.note, by=auth.user_id)
    stmt = stmt.on_conflict_do_update(index_elements=["company_id", "agent"],
                                      set_={"paused": body.paused, "note": body.note, "by": auth.user_id,
                                            "at": dt.datetime.now(dt.UTC)})
    db.execute(stmt)
    db.flush()
    row = db.scalar(select(AgentSwitch).where(AgentSwitch.agent == agent))
    guard.invalidate(auth.company_id)
    audit.record(company_id=auth.company_id, agent=agent, via="inline", user_id=auth.user_id,
                 decision="paused" if body.paused else "confirmed", tool="agents.switch",
                 args={"paused": body.paused, "note": body.note},
                 reason=("paused by " if body.paused else "resumed by ") + auth.user.name, status_code=200)
    by = "instance" if ({"*", agent} & _instance_paused()) else ("workspace" if body.paused else None)
    return SwitchOut(agent=agent, label=GROUP_LABELS.get(agent, agent), paused=by is not None, paused_by=by,
                     note=row.note, by=row.by, at=row.at)


# --- limits ------------------------------------------------------------------------------------------

class LimitIn(BaseModel):
    scope: Literal["token", "copilot_user", "agent"]
    ref: str = Field(min_length=1, max_length=200)
    calls_per_minute: int | None = Field(None, ge=0, le=100000)
    spend_usd_per_day: Decimal | None = Field(None, ge=0, le=Decimal("1000000"))


@router.get("/limits", response_model=LimitsOut)
def get_limits(auth: Manage, db: DBDep) -> LimitsOut:
    """Defaults and this workspace's limit rows."""
    return _limits(db)


@router.put("/limits", response_model=LimitsOut)
def put_limit(body: LimitIn, auth: Manage, db: DBDep) -> LimitsOut:
    """Set a limit for a token, a person's copilot or a job agent. Both values empty → back to defaults."""
    if body.scope == "agent":
        if body.ref not in policy.POLICIES:
            raise ApiError(422, "unknown_agent", f"There is no agent called {body.ref!r}.")
    else:
        try:
            body.ref = str(uuid.UUID(body.ref))
        except ValueError:
            raise ApiError(422, "bad_ref", "A token or person limit needs their id.") from None
    existing = db.scalar(select(AgentLimit).where(AgentLimit.scope == body.scope, AgentLimit.ref == body.ref))
    if body.calls_per_minute is None and body.spend_usd_per_day is None:
        if existing is not None:
            db.delete(existing)
    elif existing is None:
        db.add(AgentLimit(company_id=auth.company_id, scope=body.scope, ref=body.ref,
                          calls_per_minute=body.calls_per_minute, spend_usd_per_day=body.spend_usd_per_day,
                          updated_by=auth.user_id))
    else:
        existing.calls_per_minute, existing.spend_usd_per_day = body.calls_per_minute, body.spend_usd_per_day
        existing.updated_by, existing.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    db.flush()
    return _limits(db)


# --- research domains --------------------------------------------------------------------------------

class SettingsIn(BaseModel):
    research_domains: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("research_domains")
    @classmethod
    def _domains(cls, v: list[str]) -> list[str]:
        out = []
        for d in v:
            d = d.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
            if not DOMAIN.match(d):
                raise ValueError(f"{d!r} is not a domain name")
            if d not in out:
                out.append(d)
        return out


class SettingsOut(BaseModel):
    research_domains: list[str]
    instance_domains: list[str]


def instance_domains() -> list[str]:
    raw = os.environ.get("STUDIO_RESEARCH_DOMAINS", "")
    return sorted({d.strip().lower() for d in raw.split(",") if d.strip()})


@router.get("/settings", response_model=SettingsOut)
def get_agent_settings(auth: Manage, db: DBDep) -> SettingsOut:
    """The workspace's research domains (added to the instance list from STUDIO_RESEARCH_DOMAINS)."""
    row = db.get(AgentSettings, auth.company_id)
    return SettingsOut(research_domains=list(row.research_domains) if row else [], instance_domains=instance_domains())


@router.put("/settings", response_model=SettingsOut)
def put_agent_settings(body: SettingsIn, auth: Manage, db: DBDep) -> SettingsOut:
    stmt = insert(AgentSettings).values(company_id=auth.company_id, research_domains=body.research_domains,
                                        updated_by=auth.user_id)
    db.execute(stmt.on_conflict_do_update(index_elements=["company_id"],
                                          set_={"research_domains": body.research_domains,
                                                "updated_by": auth.user_id, "updated_at": dt.datetime.now(dt.UTC)}))
    return SettingsOut(research_domains=body.research_domains, instance_domains=instance_domains())


# --- audit log ---------------------------------------------------------------------------------------

class CallOut(BaseModel):
    id: uuid.UUID
    at: dt.datetime
    agent: str
    via: str
    decision: str
    tool: str | None
    args: dict
    reason: str | None
    status_code: int | None
    duration_ms: int | None
    user_id: uuid.UUID | None
    token_id: uuid.UUID | None
    job_id: uuid.UUID | None
    proposal_id: uuid.UUID | None
    project_id: uuid.UUID | None
    trace_id: uuid.UUID | None


class CallFilters(BaseModel):
    agent: str | None = None
    user: uuid.UUID | None = None
    token: uuid.UUID | None = None
    decision: str | None = None
    from_: dt.datetime | None = Field(None, alias="from")
    to: dt.datetime | None = None
    limit: int = Field(100, ge=1, le=1000)


def _filters(agent: str | None = None, user: uuid.UUID | None = None, token: uuid.UUID | None = None,
             decision: str | None = None, from_: Annotated[dt.datetime | None, Query(alias="from")] = None,
             to: dt.datetime | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> CallFilters:
    if decision is not None and decision not in audit.DECISIONS:
        raise ApiError(422, "bad_decision", f"Unknown decision {decision!r}.")
    return CallFilters(agent=agent, user=user, token=token, decision=decision, to=to, limit=limit,
                       **{"from": from_})


Filters = Annotated[CallFilters, Depends(_filters)]


def _query(db: DB, f: CallFilters, limit: int):
    q = select(AgentCall).order_by(AgentCall.at.desc(), AgentCall.id)
    if f.agent:
        q = q.where(AgentCall.agent == f.agent)
    if f.user:
        q = q.where(AgentCall.user_id == f.user)
    if f.token:
        q = q.where(AgentCall.token_id == f.token)
    if f.decision:
        q = q.where(AgentCall.decision == f.decision)
    if f.from_:
        q = q.where(AgentCall.at >= f.from_)
    if f.to:
        q = q.where(AgentCall.at < f.to)
    return db.scalars(q.limit(limit)).all()


@router.get("/calls", response_model=list[CallOut])
def list_calls(auth: AuditView, db: DBDep, f: Filters) -> list[AgentCall]:
    """The audit log, newest first, filtered by agent, person, token, decision and time."""
    return list(_query(db, f, f.limit))


CSV_COLUMNS = ("at", "agent", "via", "decision", "tool", "reason", "status_code", "duration_ms", "user_id",
               "token_id", "job_id", "proposal_id", "project_id", "trace_id", "id", "args")


@router.get("/calls.csv", response_class=Response,
            responses={200: {"content": {"text/csv": {}}, "description": "The audit log as CSV."}})
def export_calls(auth: AuditView, db: DBDep, f: Filters) -> Response:
    """The same rows as /agents/calls (up to 50 000) as CSV."""
    import json
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for r in _query(db, f, 50000):
        row = [r.at.isoformat(), r.agent, r.via, r.decision, r.tool or "", r.reason or "",
               r.status_code or "", r.duration_ms or "", r.user_id or "", r.token_id or "", r.job_id or "",
               r.proposal_id or "", r.project_id or "", r.trace_id or "", r.id, json.dumps(r.args)]
        w.writerow([_cell(v) if isinstance(v, str) else v for v in row])  # every text cell, not only reason
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="agent-calls.csv"'})


def _cell(v: str) -> str:
    """No spreadsheet formulas from audit text (CSV injection)."""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
