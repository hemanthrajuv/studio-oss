# SPDX-License-Identifier: AGPL-3.0-or-later
"""Eval sets, quotes and runs (learning-loop 6.2-6.4).

Sets: the company's own (`eval_sets`/`eval_cases`, editable, "save as case" from an output) and the
library's (read-only, referred to as `library:<key>`). A case's `inputs` hold what a prompt needs to run:
`variables` for the prompt's placeholders, and optionally `seed`, `width`, `height`; a case saved from an
output also keeps that output's lineage.

Run flow, through the normal generation path:
1. `quote(...)` renders the candidate and the live version on every case, stores one generation run per
   case and variant on a cost-quotes quote (`purpose="eval_run"`, never auto-run), and adds the judge
   estimate (one judge call per output).
2. `start(...)` is the yes for a quote with no money on it; a quote with money must already be accepted
   (the usual quote accept, with generation.spend), else 409 `quote_required` naming the quote.
3. Accepting queues the generation jobs; the accept hook creates the `eval_runs` row (snapshotting the case
   ids) and points each run at it. When the last output is stored, the target hook queues `evals.run`.
4. `evals.run` scores every output against the run's rubric version (evals.score, traced), inserts one
   `eval_results` row per output (append-only), then writes the means, passes and `won` (candidate mean >
   live mean and candidate passed >= live passed).

Only prompts that make pictures can be evaluated for now (image generation); text-only prompts are refused
at quote time with `text_prompt`.
"""
from __future__ import annotations

import dataclasses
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
from studio.learning import evals

KIND = "evals.run"
PURPOSE = "eval_run"
LIB = "library:"
JUDGE_USD = Decimal("0.01")        # the judge estimate per output
DEFAULT_MODEL = "mock:image"
SIZE = 1024
MAX_CASES = 200
Refused = evals.Refused

# Hooks for evals-and-arena's variant and monitor runs, which go through these routes:
# VARIANT_QUOTE[0](db, auth, *, prompt_key, set_ref, project_id, variants, rubric_version_id, params) -> quote dict
# START_BY_PURPOSE[quote purpose](db, auth, quote_id) -> run dict (after the project visibility check here)
# RUN_OUT_BY_MODE[eval_runs.mode](db, run_id) -> run dict, for modes other than 'compare'
VARIANT_QUOTE: list = []
START_BY_PURPOSE: dict = {}
RUN_OUT_BY_MODE: dict = {}


# --- sets and cases (6.2) ---------------------------------------------------------------------------------

@dataclasses.dataclass
class Case:
    id: str
    inputs: dict[str, Any]
    human_verdict: str | None


# A case saved from an output carries that output's inputs (prompt variables, lineage) and verdict, so it is
# shown, counted and run only for people who may see the output's project (learning.view there). Cases typed
# in by hand belong to the workspace's set and are shown to everyone who may manage eval sets.
_VISIBLE_CASE = """(c.from_subject_id is null or coalesce(
    (select k.project_id from keyframes k where c.from_subject_kind = 'keyframe' and k.id = c.from_subject_id),
    (select t.project_id from takes t where c.from_subject_kind = 'take' and t.id = c.from_subject_id))
    = any(cast(:ps as uuid[])))"""


def list_sets(db: Session, projects: set[uuid.UUID]) -> list[dict[str, Any]]:
    lib = library.current()
    own = db.execute(text("select s.id, s.name, s.prompt_key, s.rubric_key, s.created_at, "
                          f"(select count(*) from eval_cases c where c.set_id = s.id and {_VISIBLE_CASE}) as cases "
                          "from eval_sets s order by s.created_at desc"),
                     {"ps": [str(p) for p in projects]}).mappings().all()
    out = [{"id": str(r["id"]), "name": r["name"], "prompt_key": r["prompt_key"], "rubric_key": r["rubric_key"],
            "cases": r["cases"], "origin": "company", "read_only": False} for r in own]
    out += [{"id": LIB + k, "name": s.title, "prompt_key": s.prompt_key, "rubric_key": s.rubric_key,
             "cases": len(lib.eval_cases.get(k, [])), "origin": "library", "read_only": True}
            for k, s in sorted(lib.eval_sets.items())]
    return out


def get_set(db: Session, set_ref: str, projects: set[uuid.UUID]) -> dict[str, Any]:
    """The set with the cases the caller may see (see `_VISIBLE_CASE`)."""
    lib = library.current()
    if set_ref.startswith(LIB):
        key = set_ref[len(LIB):]
        s = lib.eval_sets.get(key)
        if s is None:
            raise Refused("not_found", "No such eval set.", 404)
        return {"id": set_ref, "name": s.title, "prompt_key": s.prompt_key, "rubric_key": s.rubric_key,
                "origin": "library", "read_only": True,
                "cases": [{"id": c.id, "inputs": c.inputs, "human_verdict": c.expected_verdict}
                          for c in lib.eval_cases.get(key, [])]}
    try:
        sid = uuid.UUID(set_ref)
    except ValueError:
        raise Refused("not_found", "No such eval set.", 404) from None
    s = db.execute(text("select id, name, prompt_key, rubric_key from eval_sets where id = :i"),
                   {"i": sid}).mappings().first()
    if s is None:
        raise Refused("not_found", "No such eval set.", 404)
    cases = db.execute(text("select c.id, c.inputs, c.human_verdict, c.from_subject_kind, c.from_subject_id "
                            f"from eval_cases c where c.set_id = :i and {_VISIBLE_CASE} order by c.created_at, c.id"),
                       {"i": sid, "ps": [str(p) for p in projects]}).mappings().all()
    return {"id": str(s["id"]), "name": s["name"], "prompt_key": s["prompt_key"], "rubric_key": s["rubric_key"],
            "origin": "company", "read_only": False,
            "cases": [{"id": str(c["id"]), "inputs": c["inputs"], "human_verdict": c["human_verdict"],
                       "from": {"kind": c["from_subject_kind"], "id": str(c["from_subject_id"])}
                       if c["from_subject_id"] else None} for c in cases]}


def create_set(db: Session, company_id, name: str, prompt_key: str | None, rubric_key: str | None, *,
               by: uuid.UUID | None) -> dict[str, Any]:
    lib = library.current()
    if not name.strip():
        raise Refused("no_name", "An eval set needs a name.", 422)
    if prompt_key and prompt_key not in lib.prompts:
        raise Refused("unknown_prompt", f"There is no prompt {prompt_key}.", 422)
    if rubric_key and rubric_key not in lib.rubrics:
        raise Refused("unknown_rubric", f"There is no rubric {rubric_key}.", 422)
    sid = db.execute(text("insert into eval_sets (company_id, name, prompt_key, rubric_key, created_by) "
                          "values (:c, :n, :p, :r, :by) returning id"),
                     {"c": str(company_id), "n": name.strip()[:200], "p": prompt_key, "r": rubric_key,
                      "by": by}).scalar_one()
    return get_set(db, str(sid), set())


def _own_set(db: Session, set_ref: str) -> uuid.UUID:
    if set_ref.startswith(LIB):
        raise Refused("library_read_only", "Eval sets that ship in the library cannot be changed in the app.")
    return uuid.UUID(get_set(db, set_ref, set())["id"])


def _case_out(db: Session, cid) -> dict[str, Any]:
    c = db.execute(text("select id, inputs, human_verdict, from_subject_kind, from_subject_id from eval_cases "
                        "where id = :i"), {"i": cid}).mappings().one()
    return {"id": str(c["id"]), "inputs": c["inputs"], "human_verdict": c["human_verdict"],
            "from": {"kind": c["from_subject_kind"], "id": str(c["from_subject_id"])} if c["from_subject_id"] else None}


def add_case(db: Session, company_id, set_ref: str, inputs: dict[str, Any], human_verdict: str | None, *,
             by: uuid.UUID | None, from_kind: str | None = None, from_id=None) -> dict[str, Any]:
    sid = _own_set(db, set_ref)
    if human_verdict not in (None, "approved", "rejected"):
        raise Refused("bad_verdict", "A case's verdict is approved, rejected or none.", 422)
    cid = db.execute(text(
        "insert into eval_cases (company_id, set_id, inputs, human_verdict, from_subject_kind, from_subject_id, "
        "created_by) values (:c, :s, cast(:i as jsonb), :v, :fk, :fi, :by) returning id"),
        {"c": str(company_id), "s": sid, "i": json.dumps(inputs), "v": human_verdict, "fk": from_kind,
         "fi": str(from_id) if from_id else None, "by": by}).scalar_one()
    return _case_out(db, cid)  # the caller just wrote it (from an output they may see, or by hand)


def case_from_output(db: Session, company_id, set_ref: str, s, *, variables: dict[str, Any] | None,
                     by: uuid.UUID | None) -> dict[str, Any]:
    """Save an output's inputs (its lineage, plus the prompt variables when given) and current verdict."""
    from studio.review import verdicts
    _own_set(db, set_ref)
    lin = dict(s.lineage or {})
    settings = dict(lin.get("settings") or {})
    inputs = {"variables": dict(variables or lin.get("variables") or {}), "seed": lin.get("seed"),
              "width": settings.get("width"), "height": settings.get("height"),
              "lineage": lin, "label": s.label, "shot_id": str(s.shot_id) if s.shot_id else None}
    cur = verdicts.current(db, s.kind, s.id)
    return add_case(db, company_id, set_ref, inputs, cur.verdict if cur else None, by=by, from_kind=s.kind,
                    from_id=s.id)


def cases_of(db: Session, set_ref: str, projects: set[uuid.UUID]) -> list[Case]:
    """The cases an eval run by this caller uses: only those they may see."""
    return [Case(c["id"], dict(c["inputs"] or {}), c["human_verdict"])
            for c in get_set(db, set_ref, projects)["cases"]]


# --- quotes and starting a run (6.3) ----------------------------------------------------------------------

def _flat(rendered: Any) -> str:
    if isinstance(rendered, str):
        return rendered
    return "".join(p if isinstance(p, str) else p.text for p in rendered)


def _makes_pictures(key: str) -> bool:
    p = library.current().prompt(key)
    families = {f.lower() for f in p.model_families}
    return key.startswith(("keyframe.", "image.", "take.", "video.")) or bool(
        families & {"image", "flux", "sdxl", "gpt-image", "imagen", "video", "kling", "veo", "seedance"})


def _request(model_id: str, prompt: str, c: Case, n: int, params: dict[str, Any] | None = None):
    from studio.generation.providers.contract import GenRequest
    i = c.inputs
    return GenRequest(model_id=model_id, operation="image.generate", prompt=prompt,
                      seed=int(i["seed"]) if i.get("seed") is not None else 1000 + n,
                      width=int(i.get("width") or SIZE), height=int(i.get("height") or SIZE),
                      params=dict(params or {}))


def quote(db: Session, auth, *, prompt_key: str, candidate_version_id: str, set_ref: str, project_id,
          rubric_version_id: str | None = None, model_id: str | None = None,
          params: dict[str, Any] | None = None) -> dict[str, Any]:
    from studio.generation import quotes
    from studio.learning import library_service as svc
    from studio.prompts.resolve import version as resolve_version
    lib = library.current()
    try:
        lib.prompt(prompt_key)
    except library.LibraryKeyMissing:
        raise Refused("not_found", f"There is no prompt {prompt_key}.", 404) from None
    if not _makes_pictures(prompt_key):
        raise Refused("text_prompt", f"{prompt_key} makes text; evals run on prompts that make pictures for now.")
    vs = svc.versions(db, lib, prompt_key)
    live = next(v for v in vs if v.status == "live")
    cand = next((v for v in vs if v.id == str(candidate_version_id)), None)
    if cand is None:
        raise Refused("not_found", "No such candidate version.", 404)
    if cand.id == live.id:
        raise Refused("already_live", f"v{cand.label} is the live version; pick a candidate.")
    projects = _learning_projects(db, auth)
    s = get_set(db, set_ref, projects)
    cases = cases_of(db, set_ref, projects)
    if not cases:
        raise Refused("no_cases", "This eval set has no cases yet.")
    if len(cases) > MAX_CASES:
        raise Refused("too_many_cases", f"An eval runs at most {MAX_CASES} cases.")
    rkey = s["rubric_key"] or _rubric_for_prompt(prompt_key)
    rv = evals.find(db, rkey, rubric_version_id) if rubric_version_id else evals.live(db, rkey)
    model = model_id or DEFAULT_MODEL
    variants = {"candidate": resolve_version(db, prompt_key, cand.id), "live": resolve_version(db, prompt_key, live.id)}
    runs = []
    for n, c in enumerate(cases):
        for variant, rp in variants.items():
            try:
                prompt = _flat(rp.render(**dict(c.inputs.get("variables") or {})))
            except Exception as e:  # noqa: BLE001 - a case that cannot fill the prompt is named
                raise Refused("case_cannot_render", f"Case {n + 1} cannot fill v{rp.label}: {e}", 422) from None
            runs.append(quotes.RunSpec(_request(model, prompt, c, n, params),
                                       {"kind": "eval", "case_id": c.id, "variant": variant},
                                       label=f"case {n + 1} {variant}"))
    context = {"prompt_key": prompt_key, "candidate_version_id": cand.id, "live_version_id": live.id,
               "rubric_version_id": rv.id, "eval_set_ref": set_ref, "case_ids": [c.id for c in cases]}
    try:
        q = quotes.create(db, auth, uuid.UUID(str(project_id)), purpose=PURPOSE, runs=runs, context=context,
                          auto_run=False)
    except quotes.QuoteError as e:
        raise Refused(e.error, e.detail, 422) from None
    return quote_out(q)


def _learning_projects(db: Session, auth) -> set[uuid.UUID]:
    from studio.learning.perms import LEARNING_VIEW
    from studio.learning.trace_routes import visible_projects
    return visible_projects(db, auth, LEARNING_VIEW)


def _rubric_for_prompt(key: str) -> str:
    from studio.review.checks import RUBRIC_FOR
    return RUBRIC_FOR["take"] if key.startswith(("take.", "video.")) else RUBRIC_FOR["keyframe"]


def quote_out(q) -> dict[str, Any]:
    ctx = (q.request or {}).get("context") or {}
    outputs = len((q.request or {}).get("runs") or [])
    judge = JUDGE_USD * outputs
    return {"quote_id": str(q.id), "state": q.state, "cases": len(ctx.get("case_ids") or []), "outputs": outputs,
            "generation_usd": str(q.total_usd), "judge_usd": str(judge),
            "total_usd": str(Decimal(q.total_usd) + judge), "gpu_seconds": str(q.gpu_seconds),
            "items": q.items, "warnings": q.warnings, "paid": Decimal(q.total_usd) > 0 or bool(q.warnings),
            "expires_at": q.expires_at.isoformat() if q.expires_at else None, **ctx}


def run_of_quote(db: Session, quote_id) -> dict[str, Any] | None:
    rid = db.execute(text("select id from eval_runs where quote_id = :q"), {"q": str(quote_id)}).scalar()
    return run_out(db, rid) if rid else None


def start(db: Session, auth, quote_id) -> dict[str, Any]:
    from studio.generation import quotes
    from studio.generation.models import Quote
    from studio.deps import load_project
    q = db.get(Quote, quote_id)
    if q is None or (q.purpose != PURPOSE and q.purpose not in START_BY_PURPOSE):
        raise Refused("not_found", "No such eval quote.", 404)
    try:
        load_project(db, auth, q.project_id)  # a quote on a project the caller cannot see does not exist
    except Exception:  # noqa: BLE001 - not_found / forbidden from deps
        raise Refused("not_found", "No such eval quote.", 404) from None
    if q.purpose != PURPOSE:
        return START_BY_PURPOSE[q.purpose](db, auth, q.id)
    if q.state in ("accepted", "used"):
        out = run_of_quote(db, q.id)
        if out is None:
            raise Refused("not_found", "This quote has no eval run.", 404)
        return out
    if quotes.needs_spend_right(q):
        raise Refused("quote_required", f"This eval spends money: approve quote {q.id} before it runs.")
    missing = quotes.may_accept(auth.project_role or auth.role, q)
    if missing:
        raise Refused("forbidden", f"Starting this eval needs {missing}.", 403)
    res = quotes.accept(db, auth, q, via="app")
    if isinstance(res, quotes.Refusal):
        raise Refused(res.error, res.detail, res.status)
    return run_of_quote(db, q.id)


def _on_accept(db: Session, q, index: int, run: dict[str, Any]) -> dict[str, Any]:
    """Quote accept hook: the eval run row (once), and each generation pointed at it."""
    ctx = (q.request or {}).get("context") or {}
    rid = db.execute(text("select id from eval_runs where quote_id = :q"), {"q": q.id}).scalar()
    if rid is None:
        rid = db.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, candidate_version_id, live_version_id, "
            "rubric_version_id, eval_set_ref, case_ids, quote_id, status, cases, created_by) values (:c, :p, :k, "
            ":cand, :live, :r, :set, :cases, :q, 'running', :n, :by) returning id"),
            {"c": q.company_id, "p": q.project_id, "k": ctx["prompt_key"], "cand": ctx["candidate_version_id"],
             "live": ctx["live_version_id"], "r": ctx["rubric_version_id"], "set": ctx["eval_set_ref"],
             "cases": ctx["case_ids"], "q": q.id, "n": len(ctx["case_ids"]), "by": q.accepted_by}).scalar_one()
    return {**dict(run.get("target") or {}), "eval_run_id": str(rid)}


def _on_stored(db: Session, target: dict[str, Any], gen_run, asset_ids: list[uuid.UUID]) -> None:
    """Generation target hook: when every output of the run is stored, queue the scoring job.

    `eval_results` is append-only (the app role may only insert), so results are written once, scored, by
    `evals.run`, which reads the outputs from the generation runs themselves (their target and media ids).
    Hooks of one eval serialise on the eval run's row lock; the current run is counted even before flush."""
    from studio.jobs import queue
    db.flush()
    rid = target["eval_run_id"]
    run = db.execute(text("select cases, job_id, project_id, created_by from eval_runs where id = :r for update"),
                     {"r": rid}).mappings().one()
    got = db.execute(text("select count(*) from generation_runs where target->>'eval_run_id' = :r "
                          "and (state = 'succeeded' or id = :me)"), {"r": rid, "me": gen_run.id}).scalar()
    if got >= 2 * run["cases"] and run["job_id"] is None:
        job = queue.enqueue(db, gen_run.company_id, KIND, {"eval_run_id": str(rid)}, project_id=run["project_id"],
                            created_by=run["created_by"])
        db.execute(text("update eval_runs set job_id = :j where id = :r"), {"j": job.id, "r": rid})


# --- the run (6.4) ----------------------------------------------------------------------------------------

def won(candidate_mean: float, live_mean: float, candidate_passed: int, live_passed: int) -> bool:
    return candidate_mean > live_mean and candidate_passed >= live_passed


@handler(KIND, pool="llm", max_attempts=2)
def run(ctx: JobContext) -> dict:
    rid = ctx.input["eval_run_id"]
    with tenant_session(ctx.company_id) as db:
        er = db.execute(text("select * from eval_runs where id = :r"), {"r": rid}).mappings().one()
        rv = evals.version_by_id(db, str(er["rubric_version_id"]))
        if rv is None:
            raise LookupError("the run's rubric version is gone")
        r = evals.review_rubric(rv)
        outputs = db.execute(text(
            "select id, target, output_media_ids, cost_usd from generation_runs "
            "where target->>'eval_run_id' = :r and state = 'succeeded' "
            "order by target->>'case_id', target->>'variant'"), {"r": rid}).mappings().all()
        done = {(x["case_id"], x["variant"]): x for x in db.execute(text(
            "select case_id, variant, score, passed from eval_results where run_id = :r"), {"r": rid}).mappings()}
        db.execute(text("update eval_runs set trace_id = :t where id = :r"), {"t": ctx.id, "r": rid})
    scores: dict[str, list[tuple[float, bool]]] = {"candidate": [], "live": []}
    for i, o in enumerate(outputs):
        case_id, variant = o["target"]["case_id"], o["target"]["variant"]
        prior = done.get((case_id, variant))
        if prior is not None:  # scored on an earlier attempt
            scores[variant].append((float(prior["score"] or 0), bool(prior["passed"])))
            continue
        ctx.check()
        ctx.progress(f"Judging output {i + 1} of {len(outputs)}")
        media = str(o["output_media_ids"][0]) if o["output_media_ids"] else None
        if media is None:
            s_score, s_passed, crit = 0.0, False, []
        else:
            s = evals.score(ctx.company_id, r, [media], label=f"case {case_id} ({variant})",
                            project_id=ctx.project_id, job_id=ctx.id, user_id=ctx.job.created_by)
            s_score, s_passed, crit = s.score, s.passed, s.criteria
        scores[variant].append((s_score, s_passed))
        with tenant_session(ctx.company_id) as db:
            db.execute(text(
                "insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, passed, criteria) "
                "values (:c, :r, :k, :v, cast(:o as jsonb), :s, :p, cast(:cr as jsonb)) "
                "on conflict (run_id, case_id, variant) do nothing"),
                {"c": str(ctx.company_id), "r": rid, "k": case_id, "v": variant,
                 "o": json.dumps({"media_id": media, "gen_run_id": str(o["id"]), "cost_usd": str(o["cost_usd"] or 0)}),
                 "s": round(s_score, 4), "p": s_passed, "cr": json.dumps(crit)})

    def mean(xs):
        return round(sum(x for x, _ in xs) / len(xs), 4) if xs else 0.0
    cm, lm = mean(scores["candidate"]), mean(scores["live"])
    cp, lp = sum(1 for _, p in scores["candidate"] if p), sum(1 for _, p in scores["live"] if p)
    w = won(cm, lm, cp, lp)
    with tenant_session(ctx.company_id) as db:
        gen = sum((Decimal(o["cost_usd"] or 0) for o in outputs), Decimal(0))
        judge = db.execute(text("select coalesce(sum(cost_usd), 0) from model_calls where job_id = :j"),
                           {"j": ctx.id}).scalar()
        db.execute(text("update eval_runs set status = 'done', candidate_mean = :cm, live_mean = :lm, "
                        "candidate_passed = :cp, live_passed = :lp, won = :w, cost_usd = :cost, finished_at = now() "
                        "where id = :r"), {"cm": cm, "lm": lm, "cp": cp, "lp": lp, "w": w,
                                          "cost": gen + Decimal(judge or 0), "r": rid})
    return {"candidate_mean": cm, "live_mean": lm, "candidate_passed": cp, "live_passed": lp, "won": w}


def project_of(db: Session, run_id) -> uuid.UUID | None:
    return db.execute(text("select project_id from eval_runs where id = :r"), {"r": str(run_id)}).scalar()


def run_out(db: Session, run_id) -> dict[str, Any] | None:
    er = db.execute(text("select * from eval_runs where id = :r"), {"r": str(run_id)}).mappings().first()
    if er is None:
        return None
    mode = er.get("mode") or "compare"
    if mode != "compare" and mode in RUN_OUT_BY_MODE:
        return RUN_OUT_BY_MODE[mode](db, er["id"])
    rows = db.execute(text("select case_id, variant, score, passed, criteria, output_ref from eval_results "
                           "where run_id = :r order by case_id, variant"), {"r": str(run_id)}).mappings().all()
    by_criterion: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        for c in row["criteria"] or []:
            by_criterion.setdefault(c["key"], {"candidate": [], "live": []})[row["variant"]].append(float(c["score"]))
    crit = {k: {v: round(sum(xs) / len(xs), 4) if xs else None for v, xs in d.items()}
            for k, d in by_criterion.items()}

    def f(x):
        return float(x) if x is not None else None
    return {"id": str(er["id"]), "status": er["status"], "prompt_key": er["prompt_key"],
            "project_id": str(er["project_id"]),
            "mode": mode, "candidate_version_id": _s(er["candidate_version_id"]),
            "live_version_id": _s(er["live_version_id"]),
            "rubric_version_id": _s(er["rubric_version_id"]), "eval_set_ref": er["eval_set_ref"],
            "cases": er["cases"], "candidate_mean": f(er["candidate_mean"]), "live_mean": f(er["live_mean"]),
            "candidate_passed": er["candidate_passed"], "live_passed": er["live_passed"], "won": er["won"],
            "cost_usd": str(er["cost_usd"]) if er["cost_usd"] is not None else None,
            "quote_id": str(er["quote_id"]) if er["quote_id"] else None,
            "trace_id": str(er["trace_id"]) if er["trace_id"] else None,
            "created_at": er["created_at"].isoformat(), "finished_at": er["finished_at"].isoformat()
            if er["finished_at"] else None, "by_criterion": crit,
            "results": [{"case_id": x["case_id"], "variant": x["variant"], "score": f(x["score"]),
                         "passed": x["passed"], "media_id": (x["output_ref"] or {}).get("media_id")} for x in rows]}


def _s(x) -> str | None:
    return str(x) if x is not None else None


def list_runs(db: Session, projects: set[uuid.UUID], prompt_key: str | None = None) -> list[dict[str, Any]]:
    """Runs on the given (visible) projects, newest first."""
    if not projects:
        return []
    q = ("select id from eval_runs where project_id = any(:ps)" + (" and prompt_key = :k" if prompt_key else "")
         + " order by created_at desc limit 100")
    return [run_out(db, i) for i in db.execute(text(q), {"ps": list(projects), "k": prompt_key}).scalars().all()]


def install() -> None:
    from studio.generation import quotes, runner
    quotes.ACCEPT_HOOKS[PURPOSE] = _on_accept
    runner.TARGET_HOOKS["eval"] = _on_stored


install()
