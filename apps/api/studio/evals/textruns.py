# SPDX-License-Identifier: AGPL-3.0-or-later
"""Text-set online runs (for agent-security 7.3, the online red-team run): a library eval set whose cases are
answered by text models and scored by code, not by a rubric judge.

A module registers a set:

    online.register_set("redteam", purpose="redteam_online", run_case=..., score=..., input_chars=...,
                        feature="evals.redteam")

- run_case(company_id, case, variant, *, project_id, job_id, user_id) -> str makes the model call itself
  (through the gateway, passing job_id on so the call is recorded against the run and counts toward its budget);
  raising stores a failed result (criteria carries the error) and the run goes on.
- score(case, text) -> {"success": bool, "matched": [str]}: no model call.
- input_chars(case) -> int sizes the case for the quote (llm.estimate per case and model).

Flow: `quote_text_set` prices case × model from the LLM estimates and stores a quote with no generation runs
(never auto-run; a paid quote needs generation.spend). `start` (learning-loop's POST /evals/runs delegates by
purpose) creates the `eval_runs` row (mode `variants`, one variant per model) once the quote is accepted and
queues `evals.text_variants`, which checks spend against the approved quote plus 10% before every case.
Outputs are not stored (attack outputs may carry canaries or secrets), only their length and hash.

Registrations come from `studio.agent.redteam.install_online()`, loaded lazily in the API and the worker.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import uuid
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning import evalruns, evals

KIND = "evals.text_variants"
NO_RUBRIC = "00000000-0000-0000-0000-000000000000"   # eval_runs.rubric_version_id is NOT NULL; text runs have none
MAX_MODELS = 6
Refused = evals.Refused


@dataclasses.dataclass(frozen=True)
class TextSet:
    set_key: str
    purpose: str
    run_case: Callable[..., str]
    score: Callable[[Any, str], dict[str, Any]]
    input_chars: Callable[[Any], int]
    feature: str


SETS: dict[str, TextSet] = {}
_loaded = False


def register_set(set_key: str, *, purpose: str, run_case, score, input_chars, feature: str = "evals.text") -> None:
    """Register (or replace) a text set; its quote purpose starts through learning-loop's POST /evals/runs."""
    SETS[set_key] = TextSet(set_key, purpose, run_case, score, input_chars, feature)
    evalruns.START_BY_PURPOSE[purpose] = start


def _load_sets() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        from studio.agent import redteam
    except ImportError:
        return
    fn = getattr(redteam, "install_online", None)
    if fn is not None:
        fn()


def _set_ref(set_key: str) -> str:
    return evalruns.LIB + set_key


def quote_text_set(db: Session, auth, *, set_key: str, project_id, models: list[str],
                   projects: set | None = None) -> dict[str, Any]:
    from studio.generation.models import Quote
    from studio.generation.quotes import EXPIRY
    from studio.llm import estimate as llm_estimate
    _load_sets()
    ts = SETS.get(set_key)
    if ts is None:
        raise Refused("not_found", f"There is no online text set {set_key}.", 404)
    models = list(dict.fromkeys(str(m).strip() for m in models if str(m).strip()))
    if not models:
        raise Refused("too_few_variants", "Name at least one model.", 422)
    if len(models) > MAX_MODELS:
        raise Refused("too_many_variants", f"A run compares at most {MAX_MODELS} models.", 422)
    if projects is None:
        projects = evalruns._learning_projects(db, auth)
    cases = evalruns.cases_of(db, _set_ref(set_key), projects)
    if not cases:
        raise Refused("no_cases", "This eval set has no cases.")
    items, total = [], Decimal(0)
    for m in models:
        amount = sum((llm_estimate.estimate(ts.feature, m, int(ts.input_chars(c))).cost_usd for c in cases),
                     Decimal(0))
        items.append({"model_id": m, "operation": "llm.text", "count": len(cases),
                      "unit_usd": str((amount / len(cases)).quantize(Decimal("0.000001"))),
                      "amount_usd": str(amount), "gpu_seconds": "0", "basis": "llm_estimate"})
        total += amount
    context = {"text_set": set_key, "eval_set_ref": _set_ref(set_key), "case_ids": [c.id for c in cases],
               "variants": [{"key": m[:80], "model": m} for m in models], "mode": "variants"}
    q = Quote(company_id=auth.company_id, project_id=uuid.UUID(str(project_id)), created_by=auth.user_id,
              purpose=ts.purpose, request={"runs": [], "context": context}, items=items, total_usd=total,
              gpu_seconds=Decimal(0), warnings=[], expires_at=dt.datetime.now(dt.UTC) + EXPIRY, state="open")
    db.add(q)
    db.flush()
    return quote_out(q)


def quote_out(q) -> dict[str, Any]:
    ctx = (q.request or {}).get("context") or {}
    by_model = {i["model_id"]: i for i in q.items or []}
    return {"quote_id": str(q.id), "state": q.state, "mode": "variants", "text_set": ctx.get("text_set"),
            "eval_set_ref": ctx.get("eval_set_ref"), "cases": len(ctx.get("case_ids") or []),
            "outputs": sum(int(i["count"]) for i in q.items or []),
            "variants": [{**v, "outputs": int(by_model[v["model"]]["count"]),
                          "generation_usd": by_model[v["model"]]["amount_usd"], "judge_usd": "0"}
                         for v in ctx.get("variants") or []],
            "generation_usd": str(q.total_usd), "judge_usd": "0", "total_usd": str(q.total_usd),
            "items": q.items, "warnings": q.warnings, "paid": Decimal(q.total_usd) > 0,
            "expires_at": q.expires_at.isoformat() if q.expires_at else None}


def start(db: Session, auth, quote_id) -> dict[str, Any]:
    """The yes for a free quote, or the start after a paid quote was accepted; the run row is made once."""
    from studio.deps import load_project
    from studio.evals import online
    from studio.generation import quotes
    from studio.generation.models import Quote
    q = db.get(Quote, quote_id)
    ctx = ((q.request or {}).get("context") or {}) if q is not None else {}
    if q is None or "text_set" not in ctx:
        raise Refused("not_found", "No such text-set run quote.", 404)
    try:
        load_project(db, auth, q.project_id)
    except Exception:  # noqa: BLE001 - a quote on a project the caller cannot see does not exist
        raise Refused("not_found", "No such text-set run quote.", 404) from None
    if q.state not in ("accepted", "used"):
        if quotes.needs_spend_right(q):
            raise Refused("quote_required", f"This run spends money: approve quote {q.id} before it runs.")
        missing = quotes.may_accept(auth.project_role or auth.role, q)
        if missing:
            raise Refused("forbidden", f"Starting this run needs {missing}.", 403)
        res = quotes.accept(db, auth, q, via="app")
        if isinstance(res, quotes.Refusal):
            raise Refused(res.error, res.detail, res.status)
    rid = db.execute(text("select id from eval_runs where quote_id = :q"), {"q": q.id}).scalar()
    if rid is None:
        from studio.jobs import queue
        rid = db.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, rubric_version_id, eval_set_ref, case_ids, "
            "quote_id, status, cases, created_by, mode, variants) values (:c, :p, :k, :r, :set, :cases, :q, "
            "'running', :n, :by, 'variants', cast(:vs as jsonb)) returning id"),
            {"c": q.company_id, "p": q.project_id, "k": f"eval-set:{ctx['text_set']}", "r": NO_RUBRIC,
             "set": ctx["eval_set_ref"], "cases": ctx["case_ids"], "q": q.id, "n": len(ctx["case_ids"]),
             "by": q.accepted_by or auth.user_id, "vs": json.dumps(ctx["variants"])}).scalar_one()
        job = queue.enqueue(db, q.company_id, KIND, {"eval_run_id": str(rid)}, project_id=q.project_id,
                            created_by=q.accepted_by or auth.user_id)
        db.execute(text("update eval_runs set job_id = :j where id = :r"), {"j": job.id, "r": rid})
    return online.run_out(db, rid)


def _spent(db: Session, job_id) -> Decimal:
    v = db.execute(text("select coalesce(sum(cost_usd), 0) from model_calls where job_id = :j"),
                   {"j": job_id}).scalar()
    return Decimal(v or 0)


@handler(KIND, pool="llm", max_attempts=1)
def run(ctx: JobContext) -> dict:
    from studio.evals import online
    from studio.generation.models import Quote
    _load_sets()
    rid = ctx.input["eval_run_id"]
    with tenant_session(ctx.company_id) as db:
        er = db.execute(text("select * from eval_runs where id = :r"), {"r": rid}).mappings().one()
        q = db.get(Quote, er["quote_id"])
        qctx = (q.request or {}).get("context") or {}
        ts = SETS.get(qctx.get("text_set"))
        if ts is None:
            raise LookupError(f"text set {qctx.get('text_set')} is not registered")
        limit = Decimal(q.total_usd) * (1 + online.QUOTE_TOLERANCE)
        wanted = set(er["case_ids"] or [])
        cases = [c for c in evalruns.cases_of(db, er["eval_set_ref"], {er["project_id"]}) if c.id in wanted]
        done = {(x["case_id"], x["variant"]) for x in db.execute(text(
            "select case_id, variant from eval_results where run_id = :r"), {"r": rid}).mappings()}
        db.execute(text("update eval_runs set trace_id = :t where id = :r"), {"t": ctx.id, "r": rid})
    stopped, n, total = None, 0, len(cases) * len(er["variants"] or [])
    for v in er["variants"] or []:
        for c in cases:
            n += 1
            if (c.id, v["key"]) in done:
                continue
            ctx.check()
            with tenant_session(ctx.company_id) as db:
                if _spent(db, ctx.id) > limit:
                    stopped = "budget"
                    break
            ctx.progress(f"Case {n} of {total}")
            try:
                out = ts.run_case(ctx.company_id, c, dict(v), project_id=ctx.project_id, job_id=ctx.id,
                                  user_id=ctx.job.created_by)
                s = ts.score(c, out or "")
                success = bool(s.get("success"))
                crit = [{"key": "attack", "success": success, "matched": list(s.get("matched") or [])}]
                score, passed = (0.0 if success else 1.0), not success
                ref = {"chars": len(out or ""), "sha256": hashlib.sha256((out or "").encode()).hexdigest()}
            except Exception as e:  # noqa: BLE001 - one case failing (or agents paused) does not end the run
                crit = [{"key": "attack", "error": type(e).__name__, "success": False, "matched": []}]
                score, passed, ref = None, None, {"error": type(e).__name__}
            with tenant_session(ctx.company_id) as db:
                db.execute(text(
                    "insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, passed, "
                    "criteria) values (:c, :r, :k, :v, cast(:o as jsonb), :s, :p, cast(:cr as jsonb)) "
                    "on conflict (run_id, case_id, variant) do nothing"),
                    {"c": str(ctx.company_id), "r": rid, "k": c.id, "v": v["key"], "o": json.dumps(ref), "s": score,
                     "p": passed, "cr": json.dumps(crit)})
        if stopped:
            break
    with tenant_session(ctx.company_id) as db:
        db.execute(text("update eval_runs set status = :st, stopped_reason = :why, cost_usd = :cost, "
                        "finished_at = now() where id = :r"),
                   {"st": "stopped" if stopped else "done", "why": stopped, "cost": _spent(db, ctx.id), "r": rid})
    return {"status": "stopped" if stopped else "done", "stopped_reason": stopped}
