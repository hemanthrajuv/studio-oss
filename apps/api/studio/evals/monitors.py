# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drift monitors (evals-and-arena 3.2-3.3): re-run an eval set on the live prompt version on a schedule, within a
monthly budget a person approved once, and flag the prompt when its mean drops significantly below baseline.

- `quote_preview(...)` prices one run (a real quote, never accepted) and the month (runs per month × one run).
- `create(...)` needs `approve=True`: that yes is the standing approval (approved_by, approved_at, the budget).
  The first `evals.monitor` job is queued at once.
- `evals.monitor` (llm pool): a paused monitor stops here. Otherwise it quotes this run; when the month's
  spend so far plus this quote would pass the budget, the run is skipped and the monitor shows
  `waiting_budget`; else the quote is accepted under the standing approval and the live version runs as a
  one-variant run (`mode='monitor'`). Either way the next check is queued with `run_after` one cadence later.
- `after_run(...)`: the first finished run becomes the baseline; later runs are compared with it (`drift`);
  a drop sets `drift_at`/`drift` on the monitor and notifies the workspace's leads.
"""
from __future__ import annotations

import datetime as dt
import types
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning import evals

KIND = "evals.monitor"
CADENCE = {"daily": dt.timedelta(days=1), "weekly": dt.timedelta(days=7)}
RUNS_PER_MONTH = {"daily": 31, "weekly": 5}
Refused = evals.Refused


def now() -> dt.datetime:
    """The clock (tests freeze it)."""
    return dt.datetime.now(dt.UTC)


def month_start(t: dt.datetime) -> dt.datetime:
    return t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _variants(model: str) -> list[dict[str, Any]]:
    return [{"model": model, "monitor": True}]


def quote_preview(db: Session, auth, *, prompt_key: str, set_ref: str, project_id, model: str, cadence: str,
                  rubric_version_id: str | None = None) -> dict[str, Any]:
    from studio.evals import online
    if cadence not in CADENCE:
        raise Refused("bad_cadence", "A monitor runs daily or weekly.", 422)
    q = online.quote(db, auth, prompt_key=prompt_key, set_ref=set_ref, project_id=project_id,
                     variants=_variants(model), rubric_version_id=rubric_version_id, mode="monitor")
    per_run = Decimal(q["total_usd"])
    return {**q, "cadence": cadence, "run_usd": str(per_run), "runs_per_month": RUNS_PER_MONTH[cadence],
            "month_usd": str(per_run * RUNS_PER_MONTH[cadence])}


def role_of(db: Session, user_id, project_id) -> str | None:
    """The user's current effective role on the project: their project role, else their workspace role (unless
    that role only reaches projects they were added to). None when they are no longer a member."""
    from studio.people.permissions import limited_to_own_projects
    if user_id is None:
        return None
    pr = db.execute(text("select role::text from project_members where project_id = :p and user_id = :u"),
                    {"p": str(project_id), "u": str(user_id)}).scalar()
    if pr is not None:
        return pr
    wr = db.execute(text("select m.role::text from memberships m join projects p on p.org_id = m.org_id "
                         "where p.id = :p and m.user_id = :u"), {"p": str(project_id), "u": str(user_id)}).scalar()
    return None if wr is None or limited_to_own_projects(wr) else wr


def _check_may_approve(db: Session, auth, quote_id: str, project_id) -> None:
    """The person approving a monitor must hold the right a yes on its run quote needs (generation.spend for a
    paid run), and its model must carry no licence warning: a standing approval cannot acknowledge warnings
    that later runs would raise."""
    from studio.generation import quotes
    from studio.generation.models import Quote
    q = db.get(Quote, uuid.UUID(str(quote_id)))
    missing = quotes.may_accept(role_of(db, auth.user_id, project_id), q)
    if missing:
        raise Refused("forbidden", f"Approving this monitor's spend needs {missing}.", 403)
    if q.warnings:
        raise Refused("licence_warnings", "Monitors run only on models without licence warnings; this model has "
                      + ", ".join(w["key"] for w in q.warnings) + ".")


def create(db: Session, auth, *, prompt_key: str, set_ref: str, project_id, model: str, cadence: str,
           monthly_budget_usd: float, approve: bool, rubric_version_id: str | None = None,
           tolerance: float = 0.02, baseline_run_id: str | None = None) -> dict[str, Any]:
    preview = quote_preview(db, auth, prompt_key=prompt_key, set_ref=set_ref, project_id=project_id, model=model,
                            cadence=cadence, rubric_version_id=rubric_version_id)
    budget = Decimal(str(monthly_budget_usd))
    if budget <= 0:
        raise Refused("bad_budget", "A monitor needs a monthly budget above zero.", 422)
    if not approve:
        raise Refused("approval_required",
                      f"A monitor spends up to ${budget:.2f} a month (about ${Decimal(preview['run_usd']):.2f} a "
                      f"run, quote {preview['quote_id']}): approve it to create the monitor.")
    if Decimal(preview["run_usd"]) > budget:
        raise Refused("budget_too_small", f"One run costs about ${Decimal(preview['run_usd']):.2f}, more than the "
                                          f"monthly budget of ${budget:.2f}.", 422)
    if not 0 <= tolerance < 1:
        raise Refused("bad_tolerance", "The tolerance lies between 0 and 1.", 422)
    _check_may_approve(db, auth, preview["quote_id"], project_id)
    db.execute(text("update quotes set state = 'refused' where id = :q"), {"q": preview["quote_id"]})
    mid = db.execute(text(
        "insert into eval_monitors (company_id, project_id, prompt_key, eval_set_ref, rubric_version_id, model, "
        "cadence, monthly_budget_usd, run_quote_usd, approved_by, approved_at, baseline_run_id, tolerance, status, "
        "next_run_at, created_by) values (:c, :p, :k, :s, :r, :m, :cad, :b, :q, :by, :at, :base, :tol, 'active', "
        ":at, :by) returning id"),
        {"c": str(auth.company_id), "p": str(project_id), "k": prompt_key, "s": set_ref,
         "r": preview["rubric_version_id"], "m": model, "cad": cadence, "b": budget, "q": Decimal(preview["run_usd"]),
         "by": auth.user_id, "at": now(), "base": baseline_run_id, "tol": Decimal(str(tolerance))}).scalar_one()
    _enqueue(db, auth.company_id, mid, project_id, auth.user_id, now())
    return out(db, mid)


def _enqueue(db: Session, company_id, monitor_id, project_id, by, at: dt.datetime) -> None:
    from studio.jobs import queue
    job = queue.enqueue(db, uuid.UUID(str(company_id)), KIND, {"monitor_id": str(monitor_id)},
                        project_id=uuid.UUID(str(project_id)), created_by=by)
    job.run_after = at
    db.flush()


def month_spent(db: Session, monitor_id, at: dt.datetime) -> Decimal:
    """What the monitor's runs this month cost (or were quoted at while still going)."""
    v = db.execute(text(
        "select coalesce(sum(coalesce(r.cost_usd, q.total_usd + :judge * cardinality(r.case_ids))), 0) "
        "from eval_runs r left join quotes q on q.id = r.quote_id "
        "where r.monitor_id = :m and r.created_at >= :start"),
        {"m": str(monitor_id), "start": month_start(at), "judge": Decimal("0.01")}).scalar()
    return Decimal(v or 0)


@handler(KIND, pool="llm", max_attempts=2)
def tick(ctx: JobContext) -> dict:
    from studio.evals import online
    from studio.generation import quotes
    from studio.generation.models import Quote
    mid = ctx.input["monitor_id"]
    t = now()
    with tenant_session(ctx.company_id) as db:
        m = db.execute(text("select * from eval_monitors where id = :m for update"), {"m": mid}).mappings().first()
        if m is None or m["status"] == "paused":
            return {"skipped": "paused" if m else "gone"}
        nxt = t + CADENCE[m["cadence"]]
        role = role_of(db, m["approved_by"], m["project_id"])
        approver = types.SimpleNamespace(company_id=uuid.UUID(str(ctx.company_id)), user_id=m["approved_by"],
                                         role=role, project_role=role)
        try:
            q = online.quote(db, approver, prompt_key=m["prompt_key"], set_ref=m["eval_set_ref"],
                             project_id=m["project_id"], variants=_variants(m["model"]),
                             rubric_version_id=str(m["rubric_version_id"]), mode="monitor", monitor_id=str(mid),
                             projects={m["project_id"]})
        except Refused as e:
            db.execute(text("update eval_monitors set next_run_at = :n where id = :m"), {"n": nxt, "m": mid})
            _enqueue(db, ctx.company_id, mid, m["project_id"], m["approved_by"], nxt)
            return {"skipped": e.code}
        spent = month_spent(db, mid, t)
        if spent + Decimal(q["total_usd"]) > Decimal(m["monthly_budget_usd"]):
            db.execute(text("update quotes set state = 'refused' where id = :q"), {"q": q["quote_id"]})
            db.execute(text("update eval_monitors set status = 'waiting_budget', next_run_at = :n where id = :m"),
                       {"n": nxt, "m": mid})
            _enqueue(db, ctx.company_id, mid, m["project_id"], m["approved_by"], nxt)
            return {"skipped": "budget", "spent": str(spent), "quote": q["total_usd"]}
        quote = db.get(Quote, uuid.UUID(q["quote_id"]))
        missing = quotes.may_accept(role, quote)
        why = (f"its approver no longer holds {missing}" if missing else
               "its model now has a licence warning" if quote.warnings else None)
        if why:  # the standing approval no longer covers this run: pause until someone approves again
            quote.state = "refused"
            db.execute(text("update eval_monitors set status = 'paused', next_run_at = null where id = :m"),
                       {"m": mid})
            _tell_approver(db, ctx.company_id, m, f"The {m['prompt_key']} monitor was paused: {why}.")
            return {"skipped": "paused", "why": why}
        res = quotes.accept(db, approver, quote, acknowledged=[], via="workflow_run")
        if isinstance(res, quotes.Refusal):
            db.execute(text("update eval_monitors set next_run_at = :n where id = :m"), {"n": nxt, "m": mid})
            _enqueue(db, ctx.company_id, mid, m["project_id"], m["approved_by"], nxt)
            return {"skipped": res.error}
        db.execute(text("update eval_monitors set status = 'active', last_run_at = :t, next_run_at = :n "
                        "where id = :m"), {"t": t, "n": nxt, "m": mid})
        _enqueue(db, ctx.company_id, mid, m["project_id"], m["approved_by"], nxt)
        run = online.run_of_quote(db, quote.id)
    return {"run_id": run["id"] if run else None}


def _tell_approver(db: Session, company_id, m, msg: str) -> None:
    from studio.projects.notifications import notify
    if m["approved_by"] is not None:
        notify(db, uuid.UUID(str(company_id)), m["approved_by"], "evals.monitor_paused", msg,
               link=f"/evals?monitor={m['id']}", project_id=m["project_id"])


def _scores(db: Session, run_id) -> dict[str, float]:
    return {r[0]: float(r[1]) for r in db.execute(text(
        "select case_id, score from eval_results where run_id = :r and score is not null"), {"r": str(run_id)})}


def after_run(company_id, monitor_id: str, run_id: str) -> None:
    from studio.evals import drift
    with tenant_session(company_id) as db:
        m = db.execute(text("select * from eval_monitors where id = :m for update"),
                       {"m": monitor_id}).mappings().first()
        if m is None:
            return
        if m["baseline_run_id"] is None or str(m["baseline_run_id"]) == run_id:
            db.execute(text("update eval_monitors set baseline_run_id = :r where id = :m"),
                       {"r": run_id, "m": monitor_id})
            return
        res = drift.check(_scores(db, run_id), _scores(db, m["baseline_run_id"]), float(m["tolerance"]))
        res = {**res, "run_id": run_id, "baseline_run_id": str(m["baseline_run_id"])}
        if not res["drift"]:
            db.execute(text("update eval_monitors set drift = cast(:d as jsonb), drift_at = null where id = :m"),
                       {"d": _json(res), "m": monitor_id})
            return
        db.execute(text("update eval_monitors set drift = cast(:d as jsonb), drift_at = now() where id = :m"),
                   {"d": _json(res), "m": monitor_id})
        notify_leads(db, company_id, m, res)


def _json(d) -> str:
    import json
    return json.dumps(d, default=str)


def leads(db: Session, project_id) -> list[uuid.UUID]:
    """Owners, producers and directors of the workspace, and members whose role on the project is one."""
    return list(db.execute(text(
        "select user_id from memberships where role in ('owner', 'producer', 'director') "
        "union select user_id from project_members where project_id = :p and role in "
        "('owner', 'producer', 'director')"), {"p": str(project_id)}).scalars())


def notify_leads(db: Session, company_id, m, res: dict[str, Any]) -> None:
    from studio.projects.notifications import notify
    msg = (f"{m['prompt_key']} drifted: mean {res['run_mean']} against a baseline of {res['baseline_mean']} on "
           f"{res['cases']} case(s).")
    for u in leads(db, m["project_id"]):
        notify(db, uuid.UUID(str(company_id)), u, "evals.drift", msg, link=f"/evals?monitor={m['id']}",
               project_id=m["project_id"])


def out(db: Session, monitor_id) -> dict[str, Any] | None:
    m = db.execute(text("select * from eval_monitors where id = :m"), {"m": str(monitor_id)}).mappings().first()
    if m is None:
        return None
    t = now()
    spent = month_spent(db, m["id"], t)
    runs = db.execute(text("select id, status, stopped_reason, cost_usd, created_at from eval_runs "
                           "where monitor_id = :m order by created_at desc limit 12"), {"m": m["id"]}).mappings().all()
    return {"id": str(m["id"]), "project_id": str(m["project_id"]), "prompt_key": m["prompt_key"],
            "eval_set_ref": m["eval_set_ref"], "rubric_version_id": str(m["rubric_version_id"]), "model": m["model"],
            "cadence": m["cadence"], "status": m["status"], "monthly_budget_usd": str(m["monthly_budget_usd"]),
            "month_spent_usd": str(spent), "run_quote_usd": str(m["run_quote_usd"]),
            "approved_by": str(m["approved_by"]) if m["approved_by"] else None,
            "approved_at": m["approved_at"].isoformat(), "tolerance": float(m["tolerance"]),
            "baseline_run_id": str(m["baseline_run_id"]) if m["baseline_run_id"] else None,
            "last_run_at": m["last_run_at"].isoformat() if m["last_run_at"] else None,
            "next_run_at": m["next_run_at"].isoformat() if m["next_run_at"] else None,
            "drift_at": m["drift_at"].isoformat() if m["drift_at"] else None, "drift": m["drift"],
            "runs": [{"id": str(r["id"]), "status": r["status"], "stopped_reason": r["stopped_reason"],
                      "cost_usd": str(r["cost_usd"]) if r["cost_usd"] is not None else None,
                      "created_at": r["created_at"].isoformat()} for r in runs]}


def list_monitors(db: Session, projects: set[uuid.UUID], prompt_key: str | None = None) -> list[dict[str, Any]]:
    if not projects:
        return []
    ids = db.execute(text("select id from eval_monitors where project_id = any(:ps)"
                          + (" and prompt_key = :k" if prompt_key else "") + " order by created_at desc"),
                     {"ps": list(projects), "k": prompt_key}).scalars().all()
    return [out(db, i) for i in ids]


def update(db: Session, auth, monitor_id, *, status: str | None = None,
           monthly_budget_usd: float | None = None) -> dict[str, Any]:
    m = db.execute(text("select * from eval_monitors where id = :m for update"), {"m": str(monitor_id)}).mappings().first()
    if m is None:
        raise Refused("not_found", "No such monitor.", 404)
    if monthly_budget_usd is not None or (status == "active" and m["status"] == "paused"):
        # a new budget or a resume is a new standing approval by this person: check it like the first
        pv = quote_preview(db, auth, prompt_key=m["prompt_key"], set_ref=m["eval_set_ref"],
                           project_id=m["project_id"], model=m["model"], cadence=m["cadence"],
                           rubric_version_id=str(m["rubric_version_id"]))
        _check_may_approve(db, auth, pv["quote_id"], m["project_id"])
        db.execute(text("update quotes set state = 'refused' where id = :q"), {"q": pv["quote_id"]})
        if status == "active" and monthly_budget_usd is None:
            db.execute(text("update eval_monitors set approved_by = :by, approved_at = :at where id = :m"),
                       {"by": auth.user_id, "at": now(), "m": m["id"]})
    if monthly_budget_usd is not None:
        if monthly_budget_usd <= 0:
            raise Refused("bad_budget", "A monitor needs a monthly budget above zero.", 422)
        # a raised budget is a new standing approval by this person
        db.execute(text("update eval_monitors set monthly_budget_usd = :b, approved_by = :by, approved_at = :at, "
                        "status = case when status = 'waiting_budget' then 'active' else status end where id = :m"),
                   {"b": Decimal(str(monthly_budget_usd)), "by": auth.user_id, "at": now(), "m": m["id"]})
    if status == "paused":
        db.execute(text("update eval_monitors set status = 'paused' where id = :m"), {"m": m["id"]})
    elif status == "active" and m["status"] == "paused":
        db.execute(text("update eval_monitors set status = 'active', next_run_at = :at where id = :m"),
                   {"at": now(), "m": m["id"]})
        queued = db.execute(text("select 1 from jobs where kind = :k and state = 'queued' "
                                 "and input->>'monitor_id' = :m"), {"k": KIND, "m": str(m["id"])}).first()
        if not queued:
            _enqueue(db, auth.company_id, m["id"], m["project_id"], auth.user_id, now())
    elif status not in (None, "paused", "active"):
        raise Refused("bad_status", "A monitor is paused or active.", 422)
    return out(db, m["id"])
