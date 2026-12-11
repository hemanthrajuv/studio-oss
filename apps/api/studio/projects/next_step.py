# SPDX-License-Identifier: AGPL-3.0-or-later
"""The desk's derived state: current stage, stage states, progress and the next step.

Pure functions over plain values; the desk service gathers the inputs from gates, tasks and the
feature registries. Order of the next step (design "Desk and next step"): a "needs a look" gate or
item; a gate this person can pass now; the current stage's feature next steps; the earliest due open
task; the current stage's default action.

Links follow the web's routes (`project_link` is "/p/{project_id}"): a stage's default action opens
"{project_link}/{kind}", a task opens the board "{project_link}/board", a gate the desk itself.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Iterable, Sequence


@dataclasses.dataclass(frozen=True)
class StageView:
    id: object
    kind: str
    name: str
    gate: str | None          # the gate's display name ("Gate A", "Sign-off") or None
    passed: bool = False       # latest pass exists and is not reopened
    needs_look: bool = False   # passed, but what it approved has changed since


@dataclasses.dataclass(frozen=True)
class Step:
    kind: str                  # needs_look, approve, feature, task, open_stage
    label: str
    link: str | None = None
    stage_kind: str | None = None
    item_type: str | None = None
    item_id: object | None = None


@dataclasses.dataclass(frozen=True)
class OpenTask:
    id: object
    title: str
    due_on: dt.date | None
    created_at: dt.datetime
    stage_kind: str | None = None


def current_stage(stages: Sequence[StageView]) -> StageView | None:
    """The first gated stage whose gate has not passed (ungated stages are walked past); the last
    stage once every gate has passed."""
    for s in stages:
        if s.gate is not None and not s.passed:
            return s
    return stages[-1] if stages else None


def blocking_gate(stages: Sequence[StageView], index: int) -> StageView | None:
    """The nearest earlier gated stage of stages[index] whose gate has not passed, if any. A stage's
    own gate never blocks work inside it."""
    for s in reversed(stages[:index]):
        if s.gate is not None:
            return None if s.passed else s
    return None


def gate_state(s: StageView) -> str:
    """Same vocabulary as gates.stage_state: none, open, passed, needs_look."""
    if s.gate is None:
        return "none"
    if s.passed:
        return "needs_look" if s.needs_look else "passed"
    return "open"


def states(stages: Sequence[StageView]) -> list[dict]:
    """Each stage for the stage rail: its gate state, whether it is the current stage, and whether
    an earlier closed gate locks it (naming that gate in `waiting_for`)."""
    cur = current_stage(stages)
    out = []
    for i, s in enumerate(stages):
        blocker = blocking_gate(stages, i)
        out.append({"id": s.id, "kind": s.kind, "name": s.name, "gate": s.gate, "state": gate_state(s),
                    "current": cur is not None and s.id == cur.id, "locked": blocker is not None,
                    "waiting_for": blocker.gate if blocker else None})
    return out


def progress(stages: Sequence[StageView]) -> dict:
    gated = [s for s in stages if s.gate is not None]
    passed = sum(1 for s in gated if s.passed)
    return {"passed": passed, "gated": len(gated),
            "percent": round(100 * passed / len(gated)) if gated else 0}


def sort_open_tasks(tasks: Iterable[OpenTask]) -> list[OpenTask]:
    """Earliest due first, undated last, then oldest first."""
    return sorted(tasks, key=lambda t: (t.due_on is None, t.due_on or dt.date.max, t.created_at))


def derive(*, current: StageView | None, needs_look: Sequence[Step] = (), approvable: Sequence[Step] = (),
           feature: Sequence[Step] = (), open_tasks: Iterable[OpenTask] = (),
           project_link: str | None = None) -> Step | None:
    """The single next step, by the fixed order above."""
    for group in (needs_look, approvable, feature):
        if group:
            return group[0]
    ordered = sort_open_tasks(open_tasks)
    if ordered:
        t = ordered[0]
        return Step(kind="task", label=t.title, link=f"{project_link}/board" if project_link else None,
                    stage_kind=t.stage_kind,
                    item_type="task", item_id=t.id)
    if current is not None:
        link = f"{project_link}/{current.kind}" if project_link else None
        return Step(kind="open_stage", label=f"Open {current.name}", link=link, stage_kind=current.kind)
    return None
