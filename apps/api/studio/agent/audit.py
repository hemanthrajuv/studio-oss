# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent audit log: one append-only `agent_calls` row per agent action.

    audit.record(company_id=..., agent="mcp", via="mcp", decision="rate_limited", tool="takes.list",
                 args={...}, reason="over 60 calls a minute", token_id=..., status_code=429)

Arguments and the reason are redacted (studio.secrets) before they are written. Each record is written in
its own transaction, so a refusal is kept even when the caller's transaction rolls back.
"""
from __future__ import annotations

import uuid
from typing import Any

from studio import secrets
from studio.agent.models import AgentCall
from studio.db import tenant_session

DECISIONS = ("ran", "proposed", "confirmed", "dismissed", "refused_policy", "refused_permission",
             "rate_limited", "spend_limited", "paused", "fetch_refused", "secret_refused")
VIAS = ("copilot", "mcp", "job", "workflow", "inline")


def _uuid(v) -> uuid.UUID | None:
    return None if v is None else (v if isinstance(v, uuid.UUID) else uuid.UUID(str(v)))


def record(*, company_id: uuid.UUID | str, agent: str, via: str, decision: str, tool: str | None = None,
           args: dict[str, Any] | None = None, reason: str | None = None, user_id=None, token_id=None,
           job_id=None, proposal_id=None, project_id=None, trace_id=None, status_code: int | None = None,
           duration_ms: int | None = None) -> uuid.UUID:
    """Append one audit row; returns its id."""
    if decision not in DECISIONS:
        raise ValueError(f"unknown audit decision {decision!r}")
    if via not in VIAS:
        raise ValueError(f"unknown audit via {via!r}")
    row = AgentCall(company_id=_uuid(company_id), project_id=_uuid(project_id), agent=agent, via=via,
                    user_id=_uuid(user_id), token_id=_uuid(token_id), job_id=_uuid(job_id),
                    proposal_id=_uuid(proposal_id), tool=tool, args=secrets.redact(args or {}),
                    decision=decision, reason=secrets.redact_text(reason)[:2000] if reason else None,
                    status_code=status_code, duration_ms=duration_ms, trace_id=_uuid(trace_id))
    with tenant_session(company_id) as db:
        db.add(row)
        db.flush()
        return row.id
