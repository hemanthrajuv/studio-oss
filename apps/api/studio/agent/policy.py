# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent policy registry: what each agent may use and how it may write.

Every model call names an agent (`gateway.complete(agent=...)`; older callers pass only `feature`, which
`agent_for()` maps). An agent without a policy is refused before any model is reached. Tools are decided
by `authorize(agent, tool, kind, scopes)`:

- `run`: the agent may call it now (reads; MCP writes its token's scopes allow; draft writes in a run);
- `propose`: the call becomes a proposal a person confirms (in-app agents' writes and spending);
- `refuse`: not allowed; the caller audits the refusal (`enforce()` does both).

Tool kinds: `read`, `write` (create or change), `delete`, `approve`, `reject`, `gate` (gate decisions) and
`spend` (approving a quote). Agent groups are what an owner pauses (Settings → Agents & security).
"""
from __future__ import annotations

import dataclasses
import uuid
from typing import Literal

Decision = Literal["run", "propose", "refuse"]
KINDS = ("read", "write", "delete", "approve", "reject", "gate", "spend")
DESTRUCTIVE = frozenset({"delete", "approve", "reject", "gate", "spend"})
GROUPS = ("copilot", "mcp", "research", "writing", "judges", "workflows")
CATALOGUE = "catalogue"  # in `tools`: every tool of the copilot-and-mcp catalogue


class UnknownAgent(LookupError):
    def __init__(self, agent: str):
        super().__init__(f"no agent policy for {agent!r}; add one to studio.agent.policy.POLICIES")
        self.agent = agent


@dataclasses.dataclass(frozen=True)
class AgentPolicy:
    name: str
    group: str
    tools: tuple[str, ...] = ()             # catalogue tool names, or CATALOGUE for all of them
    fetch_profiles: tuple[str, ...] = ()    # studio.net egress profiles its Studio-side fetches use
    model_web_tools: Literal["none", "search", "search+fetch"] = "none"
    writes: Literal["none", "propose", "token_scoped", "run_scoped"] = "none"
    max_steps: int = 1
    description: str = ""

    def __post_init__(self):
        if self.group not in GROUPS:
            raise ValueError(f"{self.name}: unknown group {self.group!r}")


def _job(name: str, group: str = "writing", description: str = "", **kw) -> AgentPolicy:
    """A job agent: no tools, no web, no writes of its own (the job writes its draft or suggestion)."""
    return AgentPolicy(name=name, group=group, description=description, **kw)


_ALL = [
    AgentPolicy("copilot", "copilot", tools=(CATALOGUE,), writes="propose", max_steps=8,
                description="In-app assistant: reads run; writes and spending become proposals a person confirms."),
    AgentPolicy("mcp", "mcp", tools=(CATALOGUE,), writes="token_scoped", max_steps=1,
                description="MCP clients: tools by token scope; approve_quote needs the generate scope."),
    _job("writing.premise", description="Premise draft."),
    _job("writing.script_draft", description="Script draft."),
    _job("writing.script_revise", description="Script revision."),
    _job("critique", description="Script critique."),
    _job("loglines", description="Logline options."),
    _job("preproduction.breakdown", description="Script breakdown."),
    _job("preproduction.card", description="Character, location and prop cards."),
    _job("blocking.script", description="Blocking from a scene."),
    _job("readaloud.prep", description="Read-aloud script preparation."),
    _job("patterns.suggest", description="Prompt change suggestions from rejection patterns."),
    _job("demo", description="Demo and development job kinds."),
    _job("references.research", group="research", fetch_profiles=("reference-image",),
         model_web_tools="search+fetch", max_steps=1,
         description="Research with web search and fetch on the research domain allowlist; findings stay proposed."),
    _job("evals.judge", group="judges", description="Eval and arena judge."),
    _job("auto_check.judge", group="judges", description="Automatic checks on keyframes and takes."),
    _job("workflow.draft_template", group="workflows", description="Drafts a workflow template."),
    AgentPolicy("workflow.step", "workflows", writes="run_scoped", max_steps=1,
                description="A workflow step: writes draft versions inside its run only."),
    AgentPolicy("workflow.judge", "workflows", writes="run_scoped", max_steps=1,
                description="A workflow's judge: scores step outputs inside its run."),
]
POLICIES: dict[str, AgentPolicy] = {p.name: p for p in _ALL}

# Model-call features of existing callers → their agent (callers may pass agent= instead).
FEATURE_AGENTS: dict[str, str] = {
    "writing.premise": "writing.premise",
    "writing.script_draft": "writing.script_draft",
    "writing.script_revise": "writing.script_revise",
    "writing.critique": "critique",
    "writing.loglines": "loglines",
    "preproduction.breakdown": "preproduction.breakdown",
    "preproduction.card": "preproduction.card",
    "blocking.script": "blocking.script",
    "readaloud.prep": "readaloud.prep",
    "patterns.suggest": "patterns.suggest",
    "references.research": "references.research",
    "review.judge": "auto_check.judge",
    "evals.score": "evals.judge",
    "evals.redteam": "demo",  # 7.3: each case passes the agent it attacks; demo only if none is given
    "evals.judge": "evals.judge",
    "arena.judge": "evals.judge",
    "demo.write": "demo",
    "e2e.seed": "demo",  # the web e2e seed (people-and-roles 5.5) records one fake model call
}
# Every feature passed to the gateway must appear here or name a policy itself: tests/test_agent_features.py
# walks every call site in studio/ and the web e2e seeds, so a new feature cannot ship unmapped.


def get(agent: str) -> AgentPolicy:
    try:
        return POLICIES[agent]
    except KeyError:
        raise UnknownAgent(agent) from None


def agent_for(feature: str, agent: str | None = None) -> str:
    """The agent of a model call: `agent` when given, else the feature's mapped agent, else the feature
    itself (which is refused by `get()` unless it names a policy)."""
    return agent or FEATURE_AGENTS.get(feature, feature)


def agent_of_job(kind: str) -> str | None:
    """The agent a job kind runs, or None for jobs that call no agent (mail, renders, generation)."""
    a = FEATURE_AGENTS.get(kind, kind)
    return a if a in POLICIES else None


def _tool_listed(p: AgentPolicy, tool: str) -> bool:
    return CATALOGUE in p.tools or tool in p.tools


def authorize(agent: str, tool: str, kind: str, scopes: frozenset[str] | set[str] | tuple = ()) -> Decision:
    """Whether `agent` may call `tool` (of `kind`) now, as a proposal, or not at all."""
    if kind not in KINDS:
        raise ValueError(f"unknown tool kind {kind!r}")
    p = POLICIES.get(agent)
    if p is None or not _tool_listed(p, tool):
        return "refuse"
    if kind == "read":
        return "run"
    if p.writes == "propose":
        return "propose"
    if p.writes == "token_scoped":
        needed = "generate" if kind == "spend" else "write"
        return "run" if needed in set(scopes) else "refuse"
    if p.writes == "run_scoped":
        return "run" if kind == "write" else "refuse"  # draft versions only: no approve, delete, gate, spend
    return "refuse"


def mcp_annotations(kind: str) -> dict[str, bool]:
    """MCP tool annotations for a tool kind: the person's client asks before every non-read-only call and
    warns on destructive ones (approve, reject, delete, gate decisions, spending)."""
    if kind not in KINDS:
        raise ValueError(f"unknown tool kind {kind!r}")
    if kind == "read":
        return {"readOnlyHint": True, "destructiveHint": False}
    return {"readOnlyHint": False, "destructiveHint": kind in DESTRUCTIVE}


def enforce(agent: str, tool: str, kind: str, *, company_id: uuid.UUID | str, via: str,
            scopes: frozenset[str] | set[str] | tuple = (), user_id=None, token_id=None, job_id=None,
            project_id=None, args: dict | None = None, trace_id=None) -> Decision:
    """`authorize()` plus the audit row for a refusal (`refused_policy`). Callers act on the decision."""
    decision = authorize(agent, tool, kind, scopes)
    if decision == "refuse":
        from studio.agent import audit
        reason = ("no agent policy" if agent not in POLICIES else
                  f"{agent} may not call {tool}" if not _tool_listed(POLICIES[agent], tool) else
                  f"{agent} may not {kind} with {tool}")
        audit.record(company_id=company_id, agent=agent, via=via, decision="refused_policy", tool=tool,
                     args=args or {}, reason=reason, user_id=user_id, token_id=token_id, job_id=job_id,
                     project_id=project_id, trace_id=trace_id, status_code=403)
    return decision
