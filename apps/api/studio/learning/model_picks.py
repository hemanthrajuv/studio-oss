# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model picks (learning-loop 7.1): which model to use for each kind of shot, computed on read.

Scenario of a shot: the `scenario` entries of the installed `scenarios` pack, highest priority first, whose
every match rule holds on the shot list's fields (size, angle, lens, move, seconds, text on screen), the number
of people in the shot's beat and the output kind (keyframe or take); the default scenario when none matches.

Per scenario and model:
  bench   = the model's `benchmark` entry for the scenario (else for `general`), normalised 0..1 within its
            benchmark (min..max of that benchmark's scores)
  team    = approvals / votes over the current human verdicts on keyframes and takes made with the model for
            shots of the scenario
  w       = max(0.3, 1 - votes / 150)
  blended = bench * w + team * (1 - w)      (team alone when there is no benchmark; bench alone at 0 votes)
plus approval rate over all scenarios, and average cost and time per output from generation runs. Models the
company cannot use (provider not configured) or whose licence does not fit the project's intended use are
listed as skipped with the reason; the suggestion is the best model not skipped.
"""
from __future__ import annotations

import dataclasses
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

FORMULA = "blended = benchmark × w + team rating × (1 − w), where w = max(0.3, 1 − votes / 150)"
FULL_WEIGHT_VOTES = 150
FLOOR = 0.3
KINDS = ("image", "video")


@dataclasses.dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    priority: int
    default: bool
    rules: tuple[tuple[str, Any], ...]  # (field, list of values | {"min", "max"})

    def matches(self, facts: dict[str, Any]) -> bool:
        """Every rule holds. A value list matches case-insensitively; a range bounds a number. A missing fact
        fails its rule, except `output`, which is unknown when ranking for a shot rather than an output."""
        for field, rule in self.rules:
            v = facts.get(field)
            if isinstance(rule, dict):
                if v is None:
                    return False
                if rule.get("min") is not None and float(v) < float(rule["min"]):
                    return False
                if rule.get("max") is not None and float(v) > float(rule["max"]):
                    return False
            else:
                if v is None:
                    if field == "output":
                        continue
                    return False
                if _norm(v) not in {_norm(x) for x in rule}:
                    return False
        return True


def _norm(v: Any) -> Any:
    return v.strip().lower() if isinstance(v, str) else (float(v) if isinstance(v, (int, float))
                                                          and not isinstance(v, bool) else v)


def scenarios(db: Session) -> list[Scenario]:
    rows = db.execute(text("select body from pack_entries where kind = 'scenario'")).scalars().all()
    out = [Scenario(key=b["key"], label=b.get("label") or b["key"], priority=int(b.get("priority") or 0),
                    default=bool(b.get("default")), rules=tuple(sorted((b.get("match") or {}).items())))
           for b in rows]
    return sorted(out, key=lambda s: (-s.priority, s.key))


def scenario_of(scs: list[Scenario], facts: dict[str, Any]) -> Scenario | None:
    for s in scs:
        if not s.default and s.rules and s.matches(facts):
            return s
    return next((s for s in scs if s.default), None)


def people_in(db: Session, shot) -> int:
    from studio.generation import shot_refs
    try:
        return len(shot_refs.beat_cast(db, shot).characters)
    except Exception:  # noqa: BLE001 - a shot without a breakdown has no known cast
        return 0


def shot_facts(db: Session, shot, output: str | None = None) -> dict[str, Any]:
    return {"size": shot.size, "angle": shot.angle, "lens_mm": shot.lens_mm, "move": shot.move,
            "seconds": shot.seconds, "people": people_in(db, shot), "has_text": bool(shot.has_text),
            "output": output}


def shot_scenario(db: Session, shot, scs: list[Scenario] | None = None, output: str | None = None) -> Scenario | None:
    return scenario_of(scs if scs is not None else scenarios(db), shot_facts(db, shot, output))


# fn(db, scenario_key, model_id, team, votes) -> {"team": float, "arena": {...}} | None; the first dict wins.
# evals-and-arena folds the arena's win probability into the team rating (6.2).
TEAM_RATING_HOOKS: list = []


def _team_hook(db: Session, scenario_key: str, mid: str, team: float | None, votes: int) -> dict | None:
    for fn in TEAM_RATING_HOOKS:
        x = fn(db, scenario_key, mid, team, votes)
        if x is not None:
            return x
    return None


def weight(votes: int) -> float:
    return max(FLOOR, 1 - votes / FULL_WEIGHT_VOTES)


def blend(bench: float | None, team: float | None, votes: int) -> float | None:
    if bench is None:
        return team if votes else None
    if not votes or team is None:
        return bench
    w = weight(votes)
    return bench * w + team * (1 - w)


def benchmarks(db: Session) -> dict[tuple[str, str], dict[str, Any]]:
    """(scenario, model name) -> {score (0..1), raw, benchmark}."""
    rows = db.execute(text("select body from pack_entries where kind = 'benchmark'")).scalars().all()
    by_bench: dict[str, list[dict]] = {}
    for b in rows:
        by_bench.setdefault(b.get("benchmark") or "", []).append(b)
    out = {}
    for name, entries in by_bench.items():
        lo, hi = min(float(e["score"]) for e in entries), max(float(e["score"]) for e in entries)
        for e in entries:
            norm = 1.0 if hi == lo else (float(e["score"]) - lo) / (hi - lo)
            out[(e.get("scenario") or "general", str(e["model"]).lower())] = {
                "score": round(norm, 4), "raw": float(e["score"]), "benchmark": name}
    return out


_VOTES = """
with cur as (
    select distinct on (subject_kind, subject_id) subject_kind, subject_id, verdict
    from review_verdicts where subject_kind in ('keyframe', 'take')
    order by subject_kind, subject_id, created_at desc, id desc),
outs as (
    select 'keyframe' as kind, id, model_id, shot_id from keyframes
    union all
    select 'take', id, model_id, shot_id from takes)
select o.kind, o.model_id, o.shot_id, count(*) as votes,
       count(*) filter (where c.verdict = 'approved') as approvals
from cur c join outs o on o.kind = c.subject_kind and o.id = c.subject_id
where o.model_id is not null
group by o.kind, o.model_id, o.shot_id"""


def team_votes(db: Session, scs: list[Scenario]) -> tuple[dict[tuple[str, str], list[int]], dict[str, list[int]]]:
    """(scenario, model id) -> [approvals, votes], and model id -> [approvals, votes] over all scenarios."""
    from studio.preproduction.models import Shot
    rows = db.execute(text(_VOTES)).mappings().all()
    shot_ids = {r["shot_id"] for r in rows if r["shot_id"] is not None}
    shots = {s.id: s for s in db.query(Shot).filter(Shot.id.in_(shot_ids))} if shot_ids else {}
    facts = {sid: shot_facts(db, s) for sid, s in shots.items()}
    scen = {(sid, kind): scenario_of(scs, {**f, "output": kind}) for sid, f in facts.items()
            for kind in ("keyframe", "take")}
    per: dict[tuple[str, str], list[int]] = {}
    overall: dict[str, list[int]] = {}
    for r in rows:
        sc = scen.get((r["shot_id"], r["kind"]))
        key = (sc.key if sc else "general", r["model_id"])
        a = per.setdefault(key, [0, 0])
        a[0] += r["approvals"]
        a[1] += r["votes"]
        o = overall.setdefault(r["model_id"], [0, 0])
        o[0] += r["approvals"]
        o[1] += r["votes"]
    return per, overall


def run_averages(db: Session) -> dict[str, dict[str, float | None]]:
    rows = db.execute(text(
        "select model_id, avg(cost_usd) as cost, avg(wall_s) as secs, count(*) as n from generation_runs "
        "where state = 'succeeded' group by model_id")).mappings().all()
    return {r["model_id"]: {"cost_usd": float(r["cost"]) if r["cost"] is not None else None,
                            "seconds": float(r["secs"]) if r["secs"] is not None else None, "runs": r["n"]}
            for r in rows}


def rank(db: Session, company_id, scenario_key: str, *, kind: str = "image", project_id=None) -> dict[str, Any]:
    from studio.generation import catalog, licences
    scs = scenarios(db)
    sc = next((s for s in scs if s.key == scenario_key), None)
    benches = benchmarks(db)
    per, overall = team_votes(db, scs)
    avgs = run_averages(db)
    use, territories = licences.project_usage(db, project_id) if project_id else (None, [])
    models = [m for m in catalog.for_company(db, company_id) if m.spec.kind == kind]
    facts = licences.all_facts(db, company_id, [m.spec.model_id for m in models]) if project_id else {}
    rows = []
    for m in models:
        mid = m.spec.model_id
        name = mid.split(":", 1)[-1].lower()
        bench = benches.get((scenario_key, name)) or benches.get((scenario_key, mid.lower())) or \
            benches.get(("general", name)) or benches.get(("general", mid.lower()))
        approvals, votes = per.get((scenario_key, mid), [0, 0])
        team = approvals / votes if votes else None
        hooked = _team_hook(db, scenario_key, mid, team, votes)
        if isinstance(hooked, dict) and hooked.get("team") is not None:
            team = float(hooked["team"])
        o = overall.get(mid, [0, 0])
        b = bench["score"] if bench else None
        blended = blend(b, team, votes)
        skip = None
        if not m.available:
            skip = m.reason or "Not enabled for this workspace."
        elif project_id:
            warns = licences.licence_warnings(facts.get(mid) or licences.Facts(model_id=mid), use, territories)
            if warns:
                skip = warns[0].message
        reason = _reason(b, team, votes, blended)
        rows.append({"model_id": mid, "label": m.spec.label, "provider": m.provider_label,
                     "benchmark": b, "benchmark_raw": bench["raw"] if bench else None,
                     "benchmark_name": bench["benchmark"] if bench else None,
                     "team_rating": round(team, 4) if team is not None else None, "votes": votes,
                     "arena": hooked.get("arena") if isinstance(hooked, dict) else None,
                     "weight": round(weight(votes), 4) if b is not None else None,
                     "blended": round(blended, 4) if blended is not None else None,
                     "approval_rate": round(o[0] / o[1], 4) if o[1] else None,
                     "avg_cost_usd": (avgs.get(mid) or {}).get("cost_usd"),
                     "avg_seconds": (avgs.get(mid) or {}).get("seconds"),
                     "reason": reason, "skipped": skip})
    rows.sort(key=lambda r: (r["skipped"] is not None, r["blended"] is None, -(r["blended"] or 0),
                             r["avg_cost_usd"] if r["avg_cost_usd"] is not None else 1e9, r["model_id"]))
    suggested = next((r for r in rows if r["skipped"] is None and r["blended"] is not None), None)
    return {"scenario": {"key": scenario_key, "label": sc.label if sc else scenario_key},
            "scenarios": [{"key": s.key, "label": s.label} for s in scs], "kind": kind, "formula": FORMULA,
            "intended_use": use, "models": rows, "suggested": suggested["model_id"] if suggested else None,
            "skipped_above": [{"model_id": r["model_id"], "reason": r["skipped"]} for r in rows
                              if r["skipped"] and suggested and (r["blended"] or 0) > (suggested["blended"] or 0)]}


def _reason(bench, team, votes, blended) -> str:
    if bench is None and not votes:
        return "No benchmark and no verdicts yet."
    if bench is None:
        return f"No benchmark; team rating from {votes} verdict{'s' if votes != 1 else ''}."
    if not votes:
        return "No team verdicts yet, so the benchmark decides."
    w = weight(votes)
    return (f"{round(w * 100)}% benchmark, {round((1 - w) * 100)}% team rating from {votes} "
            f"verdict{'s' if votes != 1 else ''}.")
