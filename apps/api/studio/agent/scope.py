# SPDX-License-Identifier: AGPL-3.0-or-later
"""`run_scope`: what a workflow run may do on its own (agent-security 3.3).

    with scope.run_scope(company_id, run_id, step_kinds=("writing.draft",), budget_usd=Decimal("4.00")):
        ...  # the workflow's steps

The person who starts a run confirms it (with its quote); that start covers the run's draft versions and
nothing else. While a scope is active (a context variable, so it follows the run's code and nothing else),
services call `scope.check(action)` before acting:

  - `draft` (a new draft version): allowed;
  - `spend`: allowed while the run's spend plus `amount` stays within its budget, then refused;
  - `approve`, `reject`, `delete`, `gate` (pass or reopen a gate): always refused.

A refusal is audited (`agent_calls`: via `workflow`, decision `refused_policy`, the action as the tool and
the run id in the args) and raises `RunScopeRefused` (403, `run_scope_refused`). Outside a scope `check` does
nothing, so people acting through the API are unaffected.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import uuid
from collections.abc import Iterator
from decimal import Decimal

from studio.projects.errors import ApiError

ACTIONS = ("draft", "spend", "approve", "reject", "delete", "gate")
NEVER = frozenset({"approve", "reject", "delete", "gate"})


class RunScopeRefused(ApiError):
    def __init__(self, action: str, detail: str):
        super().__init__(403, "run_scope_refused", detail, action=action)
        self.action = action


@dataclasses.dataclass
class RunScope:
    company_id: uuid.UUID | str
    run_id: uuid.UUID | str
    step_kinds: tuple[str, ...] = ()
    budget_usd: Decimal = Decimal("0")
    spent_usd: Decimal = Decimal("0")
    agent: str = "workflow.step"


_current: contextvars.ContextVar[RunScope | None] = contextvars.ContextVar("studio_run_scope", default=None)


@contextlib.contextmanager
def run_scope(company_id: uuid.UUID | str, run_id: uuid.UUID | str, *, step_kinds=(), budget_usd=0,
              agent: str = "workflow.step") -> Iterator[RunScope]:
    s = RunScope(company_id, run_id, tuple(step_kinds), Decimal(str(budget_usd)), Decimal("0"), agent)
    token = _current.set(s)
    try:
        yield s
    finally:
        _current.reset(token)


def current() -> RunScope | None:
    return _current.get()


def _refuse(s: RunScope, action: str, reason: str, args: dict) -> None:
    from studio.agent import audit
    audit.record(company_id=s.company_id, agent=s.agent, via="workflow", decision="refused_policy",
                 tool=action, args={"run_id": str(s.run_id), **args}, reason=reason, status_code=403)
    raise RunScopeRefused(action, reason)


def check(action: str, *, amount=None, target: str | None = None) -> None:
    """Refuse `action` when it runs under a workflow run and the run may not do it (see module doc)."""
    if action not in ACTIONS:
        raise ValueError(f"unknown run-scope action {action!r}")
    s = _current.get()
    if s is None or action == "draft":
        return
    args = {"target": target} if target else {}
    if action in NEVER:
        _refuse(s, action, f"A workflow run cannot {action if action != 'gate' else 'decide a gate'}; a person "
                           f"has to do that.", args)
    want = Decimal(str(amount or 0))
    if s.spent_usd + want > s.budget_usd:
        _refuse(s, action, f"This would take the run's spend to {s.spent_usd + want} USD, above its budget of "
                           f"{s.budget_usd} USD.", {**args, "asked": str(want), "used": str(s.spent_usd),
                                                    "limit": str(s.budget_usd)})
    s.spent_usd += want
