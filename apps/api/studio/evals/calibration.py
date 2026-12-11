# SPDX-License-Identifier: AGPL-3.0-or-later
"""Calibration figures (evals-and-arena 4.3): how well a judge agrees with blind human labels.

Truth per item is the labellers' majority on the overall verdict (ties dropped). Against it: agreement, Cohen's
kappa and the false-pass rate (the share of human fails the judge passed), with Wilson intervals for the rates and
a seeded bootstrap interval for kappa; the same per criterion; and, where items have two or more labellers,
human-to-human kappa as the ceiling. Status against `eval_settings`: provisional below `min_labels`, else
calibrated when kappa >= kappa_min and false-pass <= false_pass_max, else failed.
"""
from __future__ import annotations

import json
import math
import random
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

DEFAULTS = {"kappa_min": 0.6, "false_pass_max": 0.10, "min_labels": 30, "arena_min_votes": 30,
            "arena_min_voters": 3}
BOOTSTRAP = 1000
Z = 1.96


def wilson(k: int, n: int) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa of (rater 1, rater 2) pass/fail pairs."""
    n = len(pairs)
    if n == 0:
        return None
    po = sum(a == b for a, b in pairs) / n
    p1 = sum(a for a, _ in pairs) / n
    p2 = sum(b for _, b in pairs) / n
    pe = p1 * p2 + (1 - p1) * (1 - p2)
    if pe >= 1:
        return 1.0 if po == 1 else 0.0
    return (po - pe) / (1 - pe)


def kappa_interval(pairs: list[tuple[bool, bool]], seed: int = 7) -> list[float] | None:
    if len(pairs) < 2:
        return None
    rng = random.Random(seed)
    ks = sorted(k for k in (kappa([pairs[rng.randrange(len(pairs))] for _ in pairs]) for _ in range(BOOTSTRAP))
                if k is not None)
    return [round(ks[int(0.025 * len(ks))], 4), round(ks[min(len(ks) - 1, int(0.975 * len(ks)))], 4)]


def figures(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """pairs = (judge passed, human truth passed)."""
    n = len(pairs)
    agree = sum(j == h for j, h in pairs)
    human_fail = [j for j, h in pairs if not h]
    fp = sum(human_fail)
    k = kappa(pairs)
    return {"n": n, "agreement": round(agree / n, 4) if n else None,
            "kappa": None if k is None else round(k, 4),
            "false_pass": round(fp / len(human_fail), 4) if human_fail else 0.0 if n else None,
            "intervals": {"agreement": wilson(agree, n), "false_pass": wilson(fp, len(human_fail)),
                          "kappa": kappa_interval(pairs)},
            "matrix": {"judge_pass_human_pass": sum(j and h for j, h in pairs), "false_pass": fp,
                       "false_fail": sum(not j and h for j, h in pairs),
                       "judge_fail_human_fail": sum(not j and not h for j, h in pairs)}}


def majority(votes: list[bool]) -> bool | None:
    yes = sum(votes)
    no = len(votes) - yes
    return None if yes == no else yes > no


def settings(db: Session) -> dict[str, Any]:
    row = db.execute(text("select kappa_min, false_pass_max, min_labels, arena_min_votes, arena_min_voters "
                          "from eval_settings")).mappings().first()
    return {**DEFAULTS, **({k: float(v) if k in ("kappa_min", "false_pass_max") else int(v)
                            for k, v in row.items()} if row else {})}


def status(fig: dict[str, Any], bar: dict[str, Any]) -> str:
    if fig["n"] < bar["min_labels"] or fig["kappa"] is None:
        return "provisional"
    ok = fig["kappa"] >= bar["kappa_min"] and (fig["false_pass"] or 0) <= bar["false_pass_max"]
    return "calibrated" if ok else "failed"


def _judge_criteria(judge_result: dict[str, Any]) -> dict[str, bool]:
    from studio.learning.evals import FAIL_BELOW
    return {c["key"]: float(c.get("score") or 0) >= FAIL_BELOW
            for c in judge_result.get("criteria") or [] if "key" in c}


def compute(db: Session, company_id, judge_ref: str) -> dict[str, Any]:
    """Figures over every labelled item of the judge's tasks; stores a `calibrations` row."""
    rows = db.execute(text(
        "select i.id, i.judge_result, l.labeller_id, l.overall, l.criteria from label_items i "
        "join label_tasks t on t.id = i.task_id join labels l on l.item_id = i.id "
        "where t.judge_ref = :r order by i.id, l.created_at, l.labeller_id"), {"r": judge_ref}).mappings().all()
    items: dict[Any, dict[str, Any]] = {}
    for r in rows:
        it = items.setdefault(r["id"], {"judge": r["judge_result"], "labels": []})
        it["labels"].append((r["labeller_id"], bool(r["overall"]), r["criteria"] or {}))
    pairs, crit_pairs, human = [], {}, []
    for it in items.values():
        truth = majority([o for _, o, _ in it["labels"]])
        if truth is not None:
            pairs.append((bool(it["judge"].get("passed")), truth))
        jc = _judge_criteria(it["judge"])
        for key, jp in jc.items():
            t = majority([bool(c[key]) for _, _, c in it["labels"] if key in c])
            if t is not None:
                crit_pairs.setdefault(key, []).append((jp, t))
        if len(it["labels"]) >= 2:
            human.append((it["labels"][0][1], it["labels"][1][1]))
    fig = figures(pairs)
    per = {k: {x: y for x, y in figures(v).items() if x != "matrix"} for k, v in sorted(crit_pairs.items())}
    hk = kappa(human)
    st = status(fig, settings(db))
    db.execute(text(
        "insert into calibrations (company_id, judge_ref, n, agreement, kappa, false_pass, intervals, per_criterion, "
        "human_kappa, status) values (:c, :r, :n, :a, :k, :f, cast(:iv as jsonb), cast(:pc as jsonb), :hk, :s)"),
        {"c": str(company_id), "r": judge_ref, "n": fig["n"], "a": fig["agreement"], "k": fig["kappa"],
         "f": fig["false_pass"], "iv": json.dumps({**fig["intervals"], "matrix": fig["matrix"]}),
         "pc": json.dumps(per), "hk": None if hk is None else round(hk, 4), "s": st})
    return {**fig, "per_criterion": per, "human_kappa": None if hk is None else round(hk, 4), "status": st}
