# SPDX-License-Identifier: AGPL-3.0-or-later
"""Budget arithmetic: planned against spent, warning thresholds and the "would this run fit" answer.

Pure functions over plain numbers; the budgets service loads budgets and usage and stores alerts.
Both metrics (credits in USD, GPU hours) are optional on a budget; an absent plan means "no limit".
"""
from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal

METRICS = ("credits", "gpu_hours")
THRESHOLDS = (80, 100)
ZERO = Decimal(0)


def _d(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value or 0))


@dataclasses.dataclass(frozen=True)
class Amount:
    credits: Decimal = ZERO
    gpu_hours: Decimal = ZERO

    def get(self, metric: str) -> Decimal:
        return getattr(self, metric)

    def __add__(self, other: Amount) -> Amount:
        return Amount(self.credits + other.credits, self.gpu_hours + other.gpu_hours)


@dataclasses.dataclass(frozen=True)
class Plan:
    """A budget's planned amounts; None means the metric is not budgeted."""
    credits: Decimal | None = None
    gpu_hours: Decimal | None = None

    def get(self, metric: str) -> Decimal | None:
        return getattr(self, metric)


def percent(planned: Decimal | None, spent: Decimal) -> int | None:
    """Whole percent used, rounded half up; None when unplanned. A zero plan with spend is 100+."""
    if planned is None:
        return None
    if planned <= 0:
        return 100 if spent > 0 else 0
    return int((spent * 100 / planned).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def row(label: str, plan: Plan | None, spent: Amount, *, stage_id=None, stage_kind=None) -> dict:
    """One line of the budget table: planned, spent, remaining and percent for both metrics."""
    out: dict = {"label": label, "stage_id": stage_id, "stage_kind": stage_kind}
    for m in METRICS:
        planned = plan.get(m) if plan else None
        used = spent.get(m)
        out[m] = {"planned": planned, "spent": used,
                  "remaining": None if planned is None else planned - used,
                  "percent": percent(planned, used)}
    return out


def table(project_plan: Plan | None, stage_plans: Mapping[object, Plan],
          spend_by_stage: Mapping[object | None, Amount],
          stages: Iterable[tuple[object, str, str]]) -> dict:
    """Planned against spent for a project.

    `stages` is the project's stages in order as (stage_id, name, kind); `spend_by_stage` maps a
    stage id (None = no stage) to what was spent. Rows: one per stage with a budget or with spend,
    in stage order, then "Other" for spend with no stage (or a stage no longer listed).
    """
    total = Amount()
    for amount in spend_by_stage.values():
        total = total + amount
    known = set()
    rows = []
    for stage_id, name, kind in stages:
        known.add(stage_id)
        spent = spend_by_stage.get(stage_id, Amount())
        plan = stage_plans.get(stage_id)
        if plan is None and spent == Amount():
            continue
        rows.append(row(name, plan, spent, stage_id=stage_id, stage_kind=kind))
    other = Amount()
    for stage_id, amount in spend_by_stage.items():
        if stage_id is None or stage_id not in known:
            other = other + amount
    if other != Amount():
        rows.append(row("Other", None, other))
    return {"project": row("Project", project_plan, total), "stages": rows}


def thresholds_reached(plan: Plan, spent: Amount) -> list[tuple[str, int]]:
    """Every (metric, threshold) the spend has reached. Storing these with a unique key and
    notifying only on a fresh insert makes each warning fire once per budget."""
    out = []
    for m in METRICS:
        p = percent(plan.get(m), spent.get(m))
        if p is None:
            continue
        out.extend((m, t) for t in THRESHOLDS if p >= t)
    return out


def warning(levels: Iterable[tuple[str, str, int]]) -> dict | None:
    """The desk banner for the highest threshold currently crossed, from (scope label, metric,
    threshold) triples; None when nothing is crossed."""
    worst = max(levels, key=lambda x: x[2], default=None)
    if worst is None:
        return None
    scope, metric, level = worst
    return {"scope": scope, "metric": metric, "level": level}


def check(plans: Iterable[tuple[str, Plan, Amount]], credits=None, gpu_hours=None) -> dict:
    """Would a run costing `credits` / `gpu_hours` fit? `plans` are the budgets that apply, as
    (scope, plan, spent) with scope "stage" or "project".

    Returns the tightest remaining per metric (None = unbudgeted), whether the run would exceed any
    budget, and by how much (the largest overrun per metric) with the scope that overruns most.
    """
    ask = {"credits": None if credits is None else _d(credits),
           "gpu_hours": None if gpu_hours is None else _d(gpu_hours)}
    remaining: dict[str, Decimal | None] = {m: None for m in METRICS}
    by: dict[str, Decimal] = {}
    scope_of: dict[str, str] = {}
    for scope, plan, spent in plans:
        for m in METRICS:
            planned = plan.get(m)
            if planned is None:
                continue
            left = planned - spent.get(m)
            if remaining[m] is None or left < remaining[m]:
                remaining[m] = left
            if ask[m] is not None and ask[m] > left:
                over = ask[m] - left
                if over > by.get(m, ZERO):
                    by[m] = over
                    scope_of[m] = scope
    return {"remaining": remaining, "would_exceed": bool(by), "by": by, "exceeds": scope_of}
