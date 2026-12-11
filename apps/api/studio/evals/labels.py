# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blind label tasks (evals-and-arena 4.2).

A lead asks for a sample for a judge; the `evals.label_sample` job takes outputs that already carry this judge's
results (eval results on the judge's rubric version, and auto-checks with its rubric, version and model),
stratified half passes and half fails, so sampling spends nothing. A judge with no results leaves the task in
`needs_scoring`: run an (approved, quoted) eval run with that judge first, then sample again.

Labellers get one item at a time: the output, its inputs and the rubric's criteria, never the judge's result or
anyone else's label; items in projects the labeller cannot see are skipped. One label per labeller and item
(a second is 409 `already_labelled`). Each label recomputes the judge's calibration.
"""
from __future__ import annotations

import json
import random
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.db import tenant_session
from studio.evals import calibration, judges
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning import evals

KIND = "evals.label_sample"
DEFAULT_N = 40
MAX_N = 400
Refused = evals.Refused


def create_task(db: Session, auth, ref: str, *, n: int = DEFAULT_N, project_ids: list | None = None) -> dict:
    j = judges.resolve(db, ref)
    n = max(2, min(int(n), MAX_N))
    from studio.jobs import queue
    tid = db.execute(text(
        "insert into label_tasks (company_id, judge_ref, rubric_version_id, sample, n, status, created_by) "
        "values (:c, :r, :rv, cast(:s as jsonb), :n, 'sampling', :by) returning id"),
        {"c": str(auth.company_id), "r": ref, "rv": j["rubric_version_id"],
         "s": json.dumps({"n": n, "project_ids": [str(p) for p in project_ids or []],
                          "judge_model": j["judge_model"], "rubric_key": j["rubric_key"],
                          "rubric_label": j["rubric_label"]}), "n": n, "by": auth.user_id}).scalar_one()
    job = queue.enqueue(db, auth.company_id, KIND, {"task_id": str(tid)}, created_by=auth.user_id)
    db.execute(text("update label_tasks set job_id = :j where id = :t"), {"j": job.id, "t": tid})
    return task_out(db, tid, None)


def _candidates(db: Session, task) -> list[dict[str, Any]]:
    """Outputs already scored by this judge: eval results on its rubric version, auto-checks on its rubric."""
    s = task["sample"]
    only = {uuid.UUID(p) for p in s.get("project_ids") or []}  # empty means no project, never all
    if not only:
        return []
    out: list[dict[str, Any]] = []
    rows = db.execute(text(
        "select r.id, r.case_id, r.variant, r.output_ref, r.score, r.passed, r.criteria, e.project_id, "
        "e.eval_set_ref, e.id as run_id from eval_results r join eval_runs e on e.id = r.run_id "
        "where e.rubric_version_id = :rv and r.passed is not null and e.project_id is not null"),
        {"rv": task["rubric_version_id"]}).mappings().all()
    for r in rows:
        if r["project_id"] not in only:
            continue
        out.append({"key": f"eval_result:{r['id']}", "project_id": r["project_id"],
                    "output_ref": {"kind": "eval_result", "id": str(r["id"]), "run_id": str(r["run_id"]),
                                   "case_id": r["case_id"], "variant": r["variant"],
                                   "media_id": (r["output_ref"] or {}).get("media_id")},
                    "inputs": {"case_id": r["case_id"], "eval_set_ref": r["eval_set_ref"],
                               "variables": _variables(db, r["eval_set_ref"], r["project_id"], r["case_id"])},
                    "judge_result": {"score": None if r["score"] is None else float(r["score"]),
                                     "passed": bool(r["passed"]), "criteria": r["criteria"] or []}})
    label = s.get("rubric_label") or ""
    if label.isdigit():
        rows = db.execute(text(
            "select id, project_id, subject_kind, subject_id, score, passed, criteria from auto_checks "
            "where status = 'done' and passed is not null and rubric_key = :k and rubric_version = :v "
            "and judge_model = :m"), {"k": s.get("rubric_key"), "v": int(label), "m": s.get("judge_model")}
        ).mappings().all()
        for r in rows:
            if r["project_id"] not in only:
                continue
            out.append({"key": f"auto_check:{r['id']}", "project_id": r["project_id"],
                        "output_ref": {"kind": r["subject_kind"], "id": str(r["subject_id"]),
                                       "auto_check_id": str(r["id"])},
                        "inputs": {"subject_kind": r["subject_kind"], "subject_id": str(r["subject_id"])},
                        "judge_result": {"score": None if r["score"] is None else float(r["score"]),
                                         "passed": bool(r["passed"]), "criteria": r["criteria"] or []}})
    return out


_CASES: dict = {}


def _variables(db: Session, set_ref: str, project_id, case_id: str) -> dict[str, Any]:
    """The case's variables (what the output was asked for), so the labeller can judge it; {} if the set is gone."""
    from studio.learning import evalruns
    k = (set_ref, project_id)
    if k not in _CASES:
        try:
            _CASES[k] = {c.id: c for c in evalruns.cases_of(db, set_ref, {project_id})}
        except evals.Refused:
            _CASES[k] = {}
    c = _CASES[k].get(case_id)
    return dict((c.inputs or {}).get("variables") or {}) if c else {}


def stratify(cands: list[dict[str, Any]], n: int, seed: str) -> list[dict[str, Any]]:
    """Half passes and half fails (the rest from the larger side when one side runs short)."""
    rng = random.Random(seed)
    passes = [c for c in cands if c["judge_result"]["passed"]]
    fails = [c for c in cands if not c["judge_result"]["passed"]]
    rng.shuffle(passes)
    rng.shuffle(fails)
    take_p = min(len(passes), max(n // 2, n - len(fails)))
    take_f = min(len(fails), n - take_p)
    picked = passes[:take_p] + fails[:take_f]
    rng.shuffle(picked)
    return picked


@handler(KIND, pool="llm", max_attempts=1)
def sample(ctx: JobContext) -> dict:
    tid = ctx.input["task_id"]
    with tenant_session(ctx.company_id) as db:
        task = db.execute(text("select * from label_tasks where id = :t"), {"t": tid}).mappings().one()
        _CASES.clear()
        picked = stratify(_candidates(db, task), int(task["n"]), str(tid))
        for pos, c in enumerate(picked, 1):
            db.execute(text(
                "insert into label_items (company_id, task_id, project_id, position, output_ref, inputs, "
                "judge_result) values (:c, :t, :p, :pos, cast(:o as jsonb), cast(:i as jsonb), cast(:j as jsonb))"),
                {"c": str(ctx.company_id), "t": tid, "p": c["project_id"], "pos": pos,
                 "o": json.dumps(c["output_ref"]), "i": json.dumps(c["inputs"]), "j": json.dumps(c["judge_result"])})
        st = "open" if picked else "needs_scoring"
        db.execute(text("update label_tasks set status = :s, n = :n where id = :t"),
                   {"s": st, "n": len(picked) if picked else task["n"], "t": tid})
    return {"items": len(picked), "status": st}


def _task(db: Session, task_id) -> Any:
    try:
        tid = uuid.UUID(str(task_id))
    except ValueError:
        raise Refused("not_found", "No such label task.", 404) from None
    t = db.execute(text("select * from label_tasks where id = :t"), {"t": tid}).mappings().first()
    if t is None:
        raise Refused("not_found", "No such label task.", 404)
    return t


def task_out(db: Session, task_id, auth, projects: set | None = None) -> dict[str, Any]:
    t = _task(db, task_id)
    j = judges.resolve(db, t["judge_ref"])
    out = {"id": str(t["id"]), "judge_ref": t["judge_ref"], "judge_model": j["judge_model"],
           "rubric_key": j["rubric_key"], "rubric_label": j["rubric_label"], "n": t["n"], "status": t["status"],
           "created_at": t["created_at"].isoformat()}
    if auth is not None and projects is not None:
        cnt = db.execute(text(
            "select count(*) as total, count(l.id) as mine from label_items i left join labels l "
            "on l.item_id = i.id and l.labeller_id = :u where i.task_id = :t and i.project_id = any(:ps)"),
            {"u": auth.user_id, "t": t["id"], "ps": list(projects)}).mappings().one()
        out.update({"items": cnt["total"], "labelled_by_me": cnt["mine"]})
    if t["status"] == "needs_scoring":
        out["detail"] = ("This judge has no scored outputs to sample. Run an eval with it first (behind a quote), "
                         "then ask for a sample again.")
    return out


def next_item(db: Session, auth, task_id, projects: set) -> dict[str, Any] | None:
    """The lowest-position item visible to the caller that they have not labelled; no judge result."""
    t = _task(db, task_id)
    row = db.execute(text(
        "select i.id, i.position, i.output_ref, i.inputs, i.project_id from label_items i where i.task_id = :t "
        "and i.project_id = any(:ps) and not exists (select 1 from labels l where l.item_id = i.id "
        "and l.labeller_id = :u) order by i.position limit 1"),
        {"t": t["id"], "ps": list(projects), "u": auth.user_id}).mappings().first()
    if row is None:
        return None
    v = evals.version_by_id(db, str(t["rubric_version_id"]))
    crit = [{"key": c["key"], "label": c.get("name") or c["key"], "question": c.get("how") or ""}
            for c in (v.criteria if v else [])]
    ref = dict(row["output_ref"])
    return {"item_id": str(row["id"]), "task_id": str(t["id"]), "position": row["position"], "n": t["n"],
            "project_id": str(row["project_id"]),
            "output": {"kind": ref.get("kind"), "media_id": ref.get("media_id"), "subject_id": ref.get("id")
                       if ref.get("kind") != "eval_result" else None},
            "inputs": row["inputs"], "criteria": crit}


def submit(db: Session, auth, task_id, item_id, projects: set, *, criteria: dict[str, bool], overall: bool,
           note: str = "", seconds: int | None = None) -> dict[str, Any]:
    t = _task(db, task_id)
    try:
        iid = uuid.UUID(str(item_id))
    except ValueError:
        raise Refused("not_found", "No such item.", 404) from None
    item = db.execute(text("select id, project_id, judge_result from label_items where id = :i and task_id = :t"),
                      {"i": iid, "t": t["id"]}).mappings().first()
    if item is None or item["project_id"] not in projects:
        raise Refused("not_found", "No such item.", 404)
    if db.execute(text("select 1 from labels where item_id = :i and labeller_id = :u"),
                  {"i": iid, "u": auth.user_id}).first():
        raise Refused("already_labelled", "You have already labelled this item.")
    db.execute(text("insert into labels (company_id, item_id, labeller_id, criteria, overall, note, seconds) "
                    "values (:c, :i, :u, cast(:cr as jsonb), :o, :n, :s)"),
               {"c": str(auth.company_id), "i": iid, "u": auth.user_id,
                "cr": json.dumps({str(k): bool(v) for k, v in (criteria or {}).items()}), "o": bool(overall),
                "n": (note or "")[:2000], "s": seconds})
    fig = calibration.compute(db, auth.company_id, t["judge_ref"])
    left = db.execute(text(
        "select count(*) from label_items i where i.task_id = :t and i.project_id = any(:ps) and not exists "
        "(select 1 from labels l where l.item_id = i.id and l.labeller_id = :u)"),
        {"t": t["id"], "ps": list(projects), "u": auth.user_id}).scalar()
    jr = item["judge_result"]
    return {"ok": True, "remaining": left, "judge": {"passed": jr.get("passed"), "score": jr.get("score")},
            "calibration": {"status": fig["status"], "n": fig["n"]}}
