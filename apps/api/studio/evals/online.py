# SPDX-License-Identifier: AGPL-3.0-or-later
"""Online variant runs (evals-and-arena 3.1): one eval set run on real models for two or more variants, each a
prompt version with a model, every output scored with one rubric version by learning-loop's `evals.score`.

Flow (the normal generation path, like learning-loop's compare runs):
1. `quote(...)` renders each variant's prompt version on every case, stores one generation run per case and
   variant on a quote (`purpose="eval_variants"`, never auto-run), and adds the judge estimate per output.
   The answer shows each variant's own generation and judge figures.
2. `start(...)` is the yes for a free quote; a quote with money must already be accepted (409 `quote_required`
   naming it). Accepting creates the `eval_runs` row (`mode='variants'`, or `'monitor'` for a monitor's run)
   and queues the generation jobs.
3. When the last output is stored, `evals.variants` scores every output. Before each one it compares what the
   run has spent (generation plus judge calls so far) with the approved quote plus `QUOTE_TOLERANCE`; past it,
   the run stops with `status='stopped'`, `stopped_reason='budget'`, and keeps the results it has.
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio import library
from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning import evalruns, evals

PURPOSE = "eval_variants"
TARGET = "eval_variant"
KIND = "evals.variants"
QUOTE_TOLERANCE = Decimal("0.10")   # a run may spend at most its approved quote plus 10%
MAX_VARIANTS = 6
Refused = evals.Refused


def _variant_key(label: str, model: str) -> str:
    return f"v{label} · {model}"


def resolve_variants(db: Session, prompt_key: str, variants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[{key, prompt_version_id, label, model}] from what the caller sent (a version id or label, or none for
    the live version; a model id)."""
    from studio.learning import library_service as svc
    lib = library.current()
    vs = svc.versions(db, lib, prompt_key)
    live = next(v for v in vs if v.status == "live")
    out, keys = [], set()
    for raw in variants:
        ref = str(raw.get("prompt_version_id") or raw.get("version") or "").strip()
        v = live if not ref else next((x for x in vs if x.id == ref or x.label == ref.lstrip("v")), None)
        if v is None:
            raise Refused("not_found", f"There is no version {ref} of {prompt_key}.", 404)
        model = str(raw.get("model") or evalruns.DEFAULT_MODEL)
        key = str(raw.get("key") or _variant_key(v.label, model))[:80]
        if key in keys:
            raise Refused("duplicate_variant", f"Two variants are both {key}.", 422)
        keys.add(key)
        out.append({"key": key, "prompt_version_id": v.id, "label": v.label, "model": model,
                    "live": v.id == live.id})
    if len(out) < 2 and not any(r.get("monitor") for r in variants):
        raise Refused("too_few_variants", "A variant run compares at least two variants.", 422)
    if len(out) > MAX_VARIANTS:
        raise Refused("too_many_variants", f"A variant run compares at most {MAX_VARIANTS} variants.", 422)
    return out


def quote(db: Session, auth, *, prompt_key: str, set_ref: str, project_id, variants: list[dict[str, Any]],
          rubric_version_id: str | None = None, params: dict[str, Any] | None = None,
          mode: str = "variants", monitor_id: str | None = None, projects: set | None = None) -> dict[str, Any]:
    from studio.generation import quotes
    from studio.prompts.resolve import version as resolve_version
    lib = library.current()
    try:
        lib.prompt(prompt_key)
    except library.LibraryKeyMissing:
        raise Refused("not_found", f"There is no prompt {prompt_key}.", 404) from None
    if not evalruns._makes_pictures(prompt_key):
        raise Refused("text_prompt", f"{prompt_key} makes text; online evals run on prompts that make pictures.")
    vs = resolve_variants(db, prompt_key, variants)
    if projects is None:
        projects = evalruns._learning_projects(db, auth)
    s = evalruns.get_set(db, set_ref, projects)
    cases = evalruns.cases_of(db, set_ref, projects)
    if not cases:
        raise Refused("no_cases", "This eval set has no cases yet.")
    if len(cases) * len(vs) > evalruns.MAX_CASES * 2:
        raise Refused("too_many_cases", "This run would make too many outputs; use fewer cases or variants.")
    rkey = s["rubric_key"] or evalruns._rubric_for_prompt(prompt_key)
    rv = evals.find(db, rkey, rubric_version_id) if rubric_version_id else evals.live(db, rkey)
    runs = []
    for v in vs:
        rp = resolve_version(db, prompt_key, v["prompt_version_id"])
        for n, c in enumerate(cases):
            try:
                prompt = evalruns._flat(rp.render(**dict(c.inputs.get("variables") or {})))
            except Exception as e:  # noqa: BLE001 - a case that cannot fill the prompt is named
                raise Refused("case_cannot_render", f"Case {n + 1} cannot fill v{rp.label}: {e}", 422) from None
            runs.append(quotes.RunSpec(evalruns._request(v["model"], prompt, c, n, params),
                                       {"kind": TARGET, "case_id": c.id, "variant": v["key"]},
                                       label=f"case {n + 1} {v['key']}"))
    context = {"prompt_key": prompt_key, "rubric_version_id": rv.id, "eval_set_ref": set_ref,
               "case_ids": [c.id for c in cases], "variants": vs, "mode": mode, "monitor_id": monitor_id}
    try:
        q = quotes.create(db, auth, uuid.UUID(str(project_id)), purpose=PURPOSE, runs=runs, context=context,
                          auto_run=False)
    except quotes.QuoteError as e:
        raise Refused(e.error, e.detail, 422) from None
    return quote_out(q)


def quote_out(q) -> dict[str, Any]:
    ctx = (q.request or {}).get("context") or {}
    runs = (q.request or {}).get("runs") or []
    per: dict[str, dict[str, Any]] = {v["key"]: {**v, "outputs": 0, "generation_usd": Decimal(0)}
                                      for v in ctx.get("variants") or []}
    items = {(i.get("model_id"), i.get("operation")): i for i in q.items or []}
    for r in runs:
        v = per.get((r.get("target") or {}).get("variant"))
        if v is None:
            continue
        v["outputs"] += 1
        req = r.get("request") or {}
        item = items.get((req.get("model_id"), req.get("operation")))
        if item and item.get("unit_usd") is not None:
            v["generation_usd"] += Decimal(str(item["unit_usd"]))
    for v in per.values():
        v["judge_usd"] = str(evalruns.JUDGE_USD * v["outputs"])
        v["generation_usd"] = str(v["generation_usd"])
    judge = evalruns.JUDGE_USD * len(runs)
    return {"quote_id": str(q.id), "state": q.state, "mode": ctx.get("mode") or "variants",
            "prompt_key": ctx.get("prompt_key"), "eval_set_ref": ctx.get("eval_set_ref"),
            "rubric_version_id": ctx.get("rubric_version_id"), "cases": len(ctx.get("case_ids") or []),
            "outputs": len(runs), "variants": list(per.values()), "generation_usd": str(q.total_usd),
            "judge_usd": str(judge), "total_usd": str(Decimal(q.total_usd) + judge),
            "gpu_seconds": str(q.gpu_seconds), "items": q.items, "warnings": q.warnings,
            "paid": Decimal(q.total_usd) > 0 or bool(q.warnings),
            "expires_at": q.expires_at.isoformat() if q.expires_at else None}


def approved_usd(q) -> Decimal:
    runs = (q.request or {}).get("runs") or []
    return Decimal(q.total_usd) + evalruns.JUDGE_USD * len(runs)


def run_of_quote(db: Session, quote_id) -> dict[str, Any] | None:
    rid = db.execute(text("select id from eval_runs where quote_id = :q"), {"q": str(quote_id)}).scalar()
    return run_out(db, rid) if rid else None


def start(db: Session, auth, quote_id) -> dict[str, Any]:
    from studio.deps import load_project
    from studio.generation import quotes
    from studio.generation.models import Quote
    q = db.get(Quote, quote_id)
    if q is None or q.purpose != PURPOSE:
        raise Refused("not_found", "No such variant run quote.", 404)
    try:
        load_project(db, auth, q.project_id)
    except Exception:  # noqa: BLE001 - a quote on a project the caller cannot see does not exist
        raise Refused("not_found", "No such variant run quote.", 404) from None
    if q.state in ("accepted", "used"):
        out = run_of_quote(db, q.id)
        if out is None:
            raise Refused("not_found", "This quote has no run.", 404)
        return out
    if quotes.needs_spend_right(q):
        raise Refused("quote_required", f"This run spends money: approve quote {q.id} before it runs.")
    missing = quotes.may_accept(auth.project_role or auth.role, q)
    if missing:
        raise Refused("forbidden", f"Starting this run needs {missing}.", 403)
    res = quotes.accept(db, auth, q, via="app")
    if isinstance(res, quotes.Refusal):
        raise Refused(res.error, res.detail, res.status)
    return run_of_quote(db, q.id)


def _on_accept(db: Session, q, index: int, run: dict[str, Any]) -> dict[str, Any]:
    """Quote accept hook: the run row (once), and each generation pointed at it."""
    ctx = (q.request or {}).get("context") or {}
    if "variants" not in ctx:  # not a quote this module made
        return dict(run.get("target") or {})
    rid = db.execute(text("select id from eval_runs where quote_id = :q"), {"q": q.id}).scalar()
    if rid is None:
        rid = db.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, rubric_version_id, eval_set_ref, case_ids, "
            "quote_id, status, cases, created_by, mode, variants, monitor_id) values (:c, :p, :k, :r, :set, :cases, "
            ":q, 'running', :n, :by, :mode, cast(:vs as jsonb), :mon) returning id"),
            {"c": q.company_id, "p": q.project_id, "k": ctx["prompt_key"], "r": ctx["rubric_version_id"],
             "set": ctx["eval_set_ref"], "cases": ctx["case_ids"], "q": q.id, "n": len(ctx["case_ids"]),
             "by": q.accepted_by, "mode": ctx.get("mode") or "variants", "vs": json.dumps(ctx["variants"]),
             "mon": ctx.get("monitor_id")}).scalar_one()
    return {**dict(run.get("target") or {}), "eval_run_id": str(rid)}


def _on_stored(db: Session, target: dict[str, Any], gen_run, asset_ids) -> None:
    """When every output of the run is stored (or failed), queue the scoring job once."""
    from studio.jobs import queue
    db.flush()
    rid = target["eval_run_id"]
    run = db.execute(text("select cases, job_id, project_id, created_by, jsonb_array_length(variants) as nv "
                          "from eval_runs where id = :r for update"), {"r": rid}).mappings().one()
    got = db.execute(text("select count(*) from generation_runs where target->>'eval_run_id' = :r "
                          "and (state = 'succeeded' or id = :me)"), {"r": rid, "me": gen_run.id}).scalar()
    if got >= run["nv"] * run["cases"] and run["job_id"] is None:
        job = queue.enqueue(db, gen_run.company_id, KIND, {"eval_run_id": str(rid)}, project_id=run["project_id"],
                            created_by=run["created_by"])
        db.execute(text("update eval_runs set job_id = :j where id = :r"), {"j": job.id, "r": rid})


def _spent(db: Session, rid: str, job_id) -> Decimal:
    gen = db.execute(text("select coalesce(sum(cost_usd), 0) from generation_runs where target->>'eval_run_id' = :r"),
                     {"r": rid}).scalar()
    judge = db.execute(text("select coalesce(sum(cost_usd), 0) from model_calls where job_id = :j"),
                       {"j": job_id}).scalar()
    return Decimal(gen or 0) + Decimal(judge or 0)


@handler(KIND, pool="llm", max_attempts=2)
def run(ctx: JobContext) -> dict:
    from studio.generation.models import Quote
    rid = ctx.input["eval_run_id"]
    with tenant_session(ctx.company_id) as db:
        er = db.execute(text("select * from eval_runs where id = :r"), {"r": rid}).mappings().one()
        rv = evals.version_by_id(db, str(er["rubric_version_id"]))
        if rv is None:
            raise LookupError("the run's rubric version is gone")
        r = evals.review_rubric(rv)
        q = db.get(Quote, er["quote_id"]) if er["quote_id"] else None
        limit = approved_usd(q) * (1 + QUOTE_TOLERANCE) if q is not None else None
        outputs = db.execute(text(
            "select id, target, output_media_ids, cost_usd from generation_runs "
            "where target->>'eval_run_id' = :r and state = 'succeeded' "
            "order by target->>'case_id', target->>'variant'"), {"r": rid}).mappings().all()
        done = {(x["case_id"], x["variant"]) for x in db.execute(text(
            "select case_id, variant from eval_results where run_id = :r"), {"r": rid}).mappings()}
        db.execute(text("update eval_runs set trace_id = :t where id = :r"), {"t": ctx.id, "r": rid})
    stopped = None
    for i, o in enumerate(outputs):
        case_id, variant = o["target"]["case_id"], o["target"]["variant"]
        if (case_id, variant) in done:
            continue
        ctx.check()
        if limit is not None:
            with tenant_session(ctx.company_id) as db:
                if _spent(db, rid, ctx.id) > limit:
                    stopped = "budget"
                    break
        ctx.progress(f"Judging output {i + 1} of {len(outputs)}")
        media = str(o["output_media_ids"][0]) if o["output_media_ids"] else None
        if media is None:
            s_score, s_passed, crit = 0.0, False, []
        else:
            s = evals.score(ctx.company_id, r, [media], label=f"case {case_id} ({variant})",
                            project_id=ctx.project_id, job_id=ctx.id, user_id=ctx.job.created_by)
            s_score, s_passed, crit = s.score, s.passed, s.criteria
        with tenant_session(ctx.company_id) as db:
            db.execute(text(
                "insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, passed, criteria) "
                "values (:c, :r, :k, :v, cast(:o as jsonb), :s, :p, cast(:cr as jsonb)) "
                "on conflict (run_id, case_id, variant) do nothing"),
                {"c": str(ctx.company_id), "r": rid, "k": case_id, "v": variant,
                 "o": json.dumps({"media_id": media, "gen_run_id": str(o["id"]), "cost_usd": str(o["cost_usd"] or 0)}),
                 "s": round(s_score, 4), "p": s_passed, "cr": json.dumps(crit)})
    with tenant_session(ctx.company_id) as db:
        cost = _spent(db, rid, ctx.id)
        db.execute(text("update eval_runs set status = :st, stopped_reason = :why, cost_usd = :cost, "
                        "finished_at = now() where id = :r"),
                   {"st": "stopped" if stopped else "done", "why": stopped, "cost": cost, "r": rid})
        if stopped:  # the generations not started yet are not needed any more
            db.execute(text("update jobs set state = 'cancelled' where state = 'queued' and kind = 'gen.run' "
                            "and input->'target'->>'eval_run_id' = :r"), {"r": rid})
        out = run_out(db, rid)
    if er["mode"] == "monitor" and er["monitor_id"]:
        from studio.evals import monitors
        monitors.after_run(ctx.company_id, str(er["monitor_id"]), rid)
    return {"status": out["status"], "stopped_reason": stopped,
            "variants": {v["key"]: v["mean"] for v in out["variants"]}}


def run_out(db: Session, run_id) -> dict[str, Any] | None:
    er = db.execute(text("select * from eval_runs where id = :r"), {"r": str(run_id)}).mappings().first()
    if er is None:
        return None
    rows = db.execute(text("select case_id, variant, score, passed, output_ref, criteria from eval_results "
                           "where run_id = :r "
                           "order by case_id, variant"), {"r": str(run_id)}).mappings().all()
    gens = db.execute(text("select target->>'variant' as variant, cost_usd, wall_s from generation_runs "
                           "where target->>'eval_run_id' = :r and state = 'succeeded'"),
                      {"r": str(run_id)}).mappings().all()
    variants = []
    for v in er["variants"] or []:
        mine = [x for x in rows if x["variant"] == v["key"]]
        g = [x for x in gens if x["variant"] == v["key"]]
        scores = [float(x["score"]) for x in mine if x["score"] is not None]
        walls = [float(x["wall_s"]) for x in g if x["wall_s"] is not None]
        variants.append({**v, "scored": len(mine), "mean": round(sum(scores) / len(scores), 4) if scores else None,
                         "passed": sum(1 for x in mine if x["passed"]),
                         "cost_usd": str(sum((Decimal(x["cost_usd"] or 0) for x in g), Decimal(0))),
                         "seconds_per_output": round(sum(walls) / len(walls), 3) if walls else None})
    return {"id": str(er["id"]), "mode": er["mode"], "status": er["status"],
            "stopped_reason": er["stopped_reason"], "prompt_key": er["prompt_key"],
            "project_id": str(er["project_id"]) if er["project_id"] else None,
            "rubric_version_id": str(er["rubric_version_id"]), "eval_set_ref": er["eval_set_ref"],
            "cases": er["cases"], "monitor_id": str(er["monitor_id"]) if er["monitor_id"] else None,
            "quote_id": str(er["quote_id"]) if er["quote_id"] else None,
            "cost_usd": str(er["cost_usd"]) if er["cost_usd"] is not None else None,
            "trace_id": str(er["trace_id"]) if er["trace_id"] else None,
            "created_at": er["created_at"].isoformat(),
            "finished_at": er["finished_at"].isoformat() if er["finished_at"] else None,
            "variants": variants,
            "results": [{"case_id": x["case_id"], "variant": x["variant"],
                         "score": float(x["score"]) if x["score"] is not None else None, "passed": x["passed"],
                         "media_id": (x["output_ref"] or {}).get("media_id"), "criteria": x["criteria"]}
                        for x in rows]}


def list_runs(db: Session, projects: set[uuid.UUID], prompt_key: str | None = None) -> list[dict[str, Any]]:
    if not projects:
        return []
    q = ("select id from eval_runs where mode <> 'compare' and project_id = any(:ps)"
         + (" and prompt_key = :k" if prompt_key else "") + " order by created_at desc limit 100")
    return [run_out(db, i) for i in db.execute(text(q), {"ps": list(projects), "k": prompt_key}).scalars().all()]


def _variant_quote(db: Session, auth, *, prompt_key, set_ref, project_id, variants, rubric_version_id=None,
                   params=None) -> dict[str, Any]:
    return quote(db, auth, prompt_key=prompt_key, set_ref=set_ref, project_id=project_id,
                 variants=[dict(v) for v in variants], rubric_version_id=rubric_version_id, params=params)


def register_set(set_key: str, **kw) -> None:
    """A text set run online (see studio.evals.textruns): agent-security's red-team set registers here."""
    from studio.evals import textruns
    textruns.register_set(set_key, **kw)


def install() -> None:
    """Generation hooks, and learning-loop's POST /evals/quote (with `variants`), POST /evals/runs and the run
    views delegating variant and monitor runs here."""
    from studio.generation import quotes, runner
    quotes.ACCEPT_HOOKS[PURPOSE] = _on_accept
    runner.TARGET_HOOKS[TARGET] = _on_stored
    if _variant_quote not in evalruns.VARIANT_QUOTE:
        evalruns.VARIANT_QUOTE.insert(0, _variant_quote)
    evalruns.START_BY_PURPOSE[PURPOSE] = start
    evalruns.RUN_OUT_BY_MODE["variants"] = run_out
    evalruns.RUN_OUT_BY_MODE["monitor"] = run_out


install()
