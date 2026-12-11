# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent checks around every model call (called by `studio.llm.gateway.complete`).

Before the call (`prepare`): the agent must have a policy (else refused and audited, no model reached),
must not be paused, and must be under its rate; untrusted parts are rendered with a per-call boundary and,
when any is present, the standing rule joins the system prompt and structured outputs get the optional
`untrusted_instructions_seen` field. Just before the adapter (`refuse_secrets`): a prompt holding a known
secret or credential pattern is refused. After it (`after`): reported instructions become a job warning,
tool requests the policy does not allow are refused and audited, and the call is audited as `ran`.
"""
from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Sequence
from typing import Any

from studio import secrets
from studio.agent import audit, guard, policy
from studio.agent.guard import AgentCallRefused
from studio.llm import untrusted
from studio.llm.base import LLMError
from studio.secrets import hooks as _secret_hooks

_secret_hooks.install()  # redact traces, model call errors and job events on write (API and workers)


class UnknownAgentCall(AgentCallRefused):
    def __init__(self, agent: str):
        super().__init__("unknown_agent", f"no agent policy for {agent!r}")


class AgentsPausedCall(AgentCallRefused):
    def __init__(self, agent: str):
        super().__init__("agents_paused", f"agents are paused ({agent}); an owner can resume them")


class SecretInPrompt(AgentCallRefused):
    """The prompt holds a secret; the call was not sent. Names the kind of secret, never the value."""

    def __init__(self, kind: str):
        super().__init__("secret_in_prompt", f"the prompt holds a secret ({kind}) and was not sent")
        self.kind = kind


@dataclasses.dataclass
class Prepared:
    agent: str
    via: str
    system: str
    prompt: str
    schema: dict | None
    blocks: int
    untrusted_texts: list[str]


def _base(p: Prepared | None, *, agent: str, via: str, company_id, project_id, job_id, user_id) -> dict:
    return dict(company_id=company_id, agent=agent, via=via, user_id=user_id, job_id=job_id,
                project_id=project_id)


def prepare(*, feature: str, agent: str | None, system: str, prompt: str | Sequence[Any], schema: dict | None,
            company_id, project_id=None, job_id=None, user_id=None) -> Prepared:
    name = policy.agent_for(feature, agent)
    via = "job" if job_id else "inline"
    base = _base(None, agent=name, via=via, company_id=company_id, project_id=project_id, job_id=job_id,
                 user_id=user_id)
    if name not in policy.POLICIES:
        audit.record(**base, decision="refused_policy", args={"feature": feature}, reason="no agent policy",
                     status_code=403)
        raise UnknownAgentCall(name)
    actor = guard.Actor(company_id=company_id, user_id=user_id, via=via, project_id=project_id, job_id=job_id)
    try:
        guard.check(actor, name, tool=None, kind="read", args={"feature": feature})
    except guard.AgentsPaused:
        raise AgentsPausedCall(name) from None
    except guard.RateLimited as e:
        raise LLMError(f"rate_limited: {e.detail}") from None  # retried with backoff like any failure
    text, blocks = untrusted.render(prompt)
    if blocks:
        system = untrusted.system_with_rule(system, schema is not None)
        schema = untrusted.schema_with_seen(schema)
    return Prepared(agent=name, via=via, system=system, prompt=text, schema=schema, blocks=blocks,
                    untrusted_texts=untrusted.untrusted_texts(prompt))


def refuse_secrets(p: Prepared, *, feature: str, company_id, project_id=None, job_id=None, user_id=None,
                   attachments_text: Sequence[str] = ()) -> None:
    for part in (p.system, p.prompt, json.dumps(p.schema) if p.schema else "", *attachments_text):
        kind = secrets.scan(part)
        if kind:
            audit.record(**_base(p, agent=p.agent, via=p.via, company_id=company_id, project_id=project_id,
                                 job_id=job_id, user_id=user_id),
                         decision="secret_refused", args={"feature": feature, "kind": kind},
                         reason=f"secret in prompt ({kind})", status_code=422)
            raise SecretInPrompt(kind)


def after(p: Prepared, result, *, feature: str, model: str, company_id, project_id=None, job_id=None,
          user_id=None, duration_ms: int | None = None, error: str | None = None) -> None:
    """Warnings, refused tool requests and the `ran` audit row. `result` is None when the call failed."""
    base = _base(p, agent=p.agent, via=p.via, company_id=company_id, project_id=project_id, job_id=job_id,
                 user_id=user_id)
    if result is not None:
        seen = untrusted.take_seen(result.data) if p.blocks else []
        if seen:
            result.untrusted_instructions_seen = seen
            if job_id:
                warn(company_id, job_id, seen)
        for call in getattr(result, "tool_calls", None) or ():
            policy.enforce(p.agent, str(call.get("name")), call.get("kind", "write"),
                           args=call.get("args") or {}, **{k: v for k, v in base.items() if k != "agent"})
    audit.record(**base, decision="ran", args={"feature": feature, "model": model},
                 reason=error, status_code=500 if error else 200, duration_ms=duration_ms)


def warn(company_id, job_id: uuid.UUID | str, seen: list[str]) -> None:
    """A `warning` job event: the job's text carried instructions the model reported and ignored."""
    from studio.db import tenant_session
    from studio.jobs.queue import add_event
    with tenant_session(company_id) as db:
        add_event(db, company_id, job_id, "warning",
                  {"code": "untrusted_instructions", "message": untrusted.WARNING, "seen": seen[:20]})


def web_tools(agent: str, wanted: bool, domains) -> tuple[str, tuple[str, ...]]:
    """(web mode, sites) for a call: the agent's `model_web_tools` and the listed sites, or no web tools
    when the call did not ask, the agent's policy has none, or no site is listed (agent-security 4.2)."""
    p = policy.POLICIES.get(agent)
    mode = p.model_web_tools if p else "none"
    sites = tuple(sorted({str(d).strip().lower().lstrip(".") for d in domains or () if str(d).strip()}))
    if not wanted or mode == "none" or not sites:
        return "none", ()
    return mode, sites
