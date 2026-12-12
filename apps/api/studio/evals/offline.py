# SPDX-License-Identifier: AGPL-3.0-or-later
"""The offline eval harness (evals-and-arena 2.2-2.3): the library's shipped eval sets replayed through the real
prompt, generation, judge and scoring code, with recorded model answers in place of real calls.

    python -m studio.evals offline [--set <key>] [--report eval-report.json]
    python -m studio.evals offline --set <key> --record --provider <id> [--model <model id>] [--yes]

For each shipped set that names a prompt, the library-live version of the prompt is rendered on every case
(`variables` in the case inputs). A prompt that makes pictures is generated on the mock provider (the real
generation request and provider code run; record mode uses the named provider), and the judge's answer for the
output is replayed by the generation request digest (`replay`). A text prompt's answer is replayed by its
rendered messages, then judged by the output's digest. Scores come from review's scoring rule.

The result is compared with the newest `eval_baselines` row for the set on that version: the run fails when
the mean drops by more than the baseline's tolerance, when a case that passed and is critical (`"critical":
true` in its inputs) now fails, when there is no baseline, or when a recording is missing (the message names
the case and the record command). Sets without a prompt (the red-team set) are listed as checked elsewhere.

Record mode is the only path that calls real models: it prints a quote from the provider's and the gateway's
estimates and proceeds only on a yes; it then writes recordings and a new baseline through the library tool.
The harness needs no database: it calls the adapter directly, without the gateway's usage ledger.
"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import uuid
from decimal import Decimal
from typing import Any, Callable

from studio.evals import replay as rp
from studio.library import loader, tool
from studio.library.schema import jtext

JUDGE_PROMPT_VERSION = "1"        # learning-loop's judge prompt (evals.SYSTEM + judge_prompt); bump on change
JUDGE_FEATURE = "evals.offline.judge"
TEXT_FEATURE = "evals.offline.model"
TOLERANCE = 0.02
TILES = 6
PICTURE_PREFIXES = ("keyframe.", "image.", "take.", "video.")


def recordings_dir(directory: pathlib.Path | None = None) -> pathlib.Path:
    return (directory or tool.library_dir()) / "recordings"


@dataclasses.dataclass
class CaseResult:
    case: str
    score: float
    passed: bool
    critical: bool
    criteria: list[dict[str, Any]]


@dataclasses.dataclass
class SetResult:
    set_key: str
    prompt_key: str | None
    version: str | None = None
    version_id: str | None = None
    status: str = "pass"          # pass | fail | missing_recording | no_baseline | no_prompt
    mean: float | None = None
    passed: int | None = None
    cases: int = 0
    baseline_mean: float | None = None
    baseline_passed: int | None = None
    tolerance: float | None = None
    changed_cases: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    message: str = ""
    results: list[CaseResult] = dataclasses.field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("pass", "no_prompt")


def _makes_pictures(lib: loader.Library, key: str) -> bool:
    fam = {f.lower() for f in lib.prompt(key).model_families}
    return key.startswith(PICTURE_PREFIXES) or bool(fam & {"image", "flux", "sdxl", "gpt-image", "imagen",
                                                          "video", "kling", "veo", "seedance"})


def _is_video(key: str) -> bool:
    return key.startswith(("take.", "video."))


def _rubric_key(lib: loader.Library, s: loader.EvalSet) -> str:
    if s.rubric_key:
        return s.rubric_key
    return "take-basics" if _is_video(s.prompt_key or "") else "keyframe-basics"


def rubric_dict(lib: loader.Library, rv: loader.RubricVersion) -> dict[str, Any]:
    """learning-loop's review_rubric shape, from a given library (the harness may run on a fixture library)."""
    from studio.learning.evals import FAIL_BELOW
    applies = lib.rubric(rv.rubric_key).applies_to
    return {"key": rv.rubric_key, "version": rv.number, "version_id": rv.id, "kind": applies[0] if applies else None,
            "threshold": rv.pass_threshold, "fail_below": FAIL_BELOW,
            "criteria": [{"key": c["key"], "label": c.get("name") or c["key"], "weight": float(c["weight"]),
                          "critical": bool(c.get("critical")), "question": c.get("how") or ""} for c in rv.criteria]}


def _gen_request(model_id: str, prompt: str, inputs: dict[str, Any], n: int, video: bool):
    from studio.generation.providers.contract import GenRequest
    return GenRequest(model_id=model_id, operation="video.t2v" if video else "image.generate", prompt=prompt,
                      seed=int(inputs["seed"]) if inputs.get("seed") is not None else 1000 + n,
                      width=int(inputs.get("width") or 1024), height=int(inputs.get("height") or 1024),
                      seconds=float(inputs.get("seconds") or 5) if video else None,
                      params=dict(inputs.get("params") or {}))


def _run_provider(provider, req, account) -> tuple[bytes, str, float]:
    """Generate one output synchronously: (bytes, content type, cost)."""
    from studio.generation.providers.contract import RunContext

    async def go():
        h = await provider.generate(req, account, RunContext())
        for _ in range(3600):
            st = await provider.status(h, account)
            if st.state == "succeeded":
                out = st.outputs[0]
                data = out.data if out.data is not None else b""
                return data, out.content_type, float(st.cost_usd or 0)
            if st.state in ("failed", "cancelled"):
                raise RuntimeError(f"generation {st.state}: {st.error or ''}")
            await asyncio.sleep(1 if provider.id != "mock" else 0)
        raise TimeoutError("generation did not finish")
    return asyncio.run(go())


def _picture(data: bytes, content_type: str, req, grid, record: bool) -> tuple[bytes, str]:
    """The picture the judge sees: the image itself, or a contact sheet of the clip (built only when recording:
    a replayed judge never looks at it)."""
    if not content_type.startswith("video/"):
        return data, content_type
    if not record:
        return b"", "image/png"
    import tempfile

    from studio.review import check_jobs, checks
    with tempfile.TemporaryDirectory() as tmp:
        src = pathlib.Path(tmp) / "clip.mp4"
        src.write_bytes(data)
        frames = check_jobs.sample(src, pathlib.Path(tmp), grid)
        cols, rows = checks.grid_shape(len(frames))
        return check_jobs.contact_sheet(frames, cols, rows), "image/png"


def _judge(adapter, r: dict[str, Any], label: str, judge_model: str, picture: tuple[bytes, str] | None,
           grid) -> dict[str, Any]:
    import jsonschema

    from studio.learning import evals as learning_evals
    from studio.llm.base import ImageInput, Request
    from studio.review import checks
    images = (ImageInput(media_id="offline", media_type=picture[1], data=picture[0]),) if picture else ()
    req = Request(feature=JUDGE_FEATURE, system=learning_evals.SYSTEM,
                  prompt=learning_evals.judge_prompt(r, label, grid), model=judge_model,
                  schema=checks.schema_for(r), images=images)
    result = adapter.complete(req, None)
    jsonschema.validate(result.data, req.schema)
    return checks.score(r, result.data or {}, grid)


@dataclasses.dataclass
class Plan:
    """What a set run uses: the live version, rubric, judge model and the per-case requests."""
    set_key: str
    version: loader.PromptVersion
    rubric: dict[str, Any]
    judge_model: str
    judge_key: str
    cases: list[tuple[loader.EvalCase, Any, str]]   # (case, generation request or None, rendered prompt)
    pictures: bool
    video: bool


def plan(lib: loader.Library, s: loader.EvalSet, *, model_id: str = "mock:image",
         judge_model: str | None = None) -> Plan:
    from studio.prompts.resolve import _from_library
    live = lib.live_prompt_version(s.prompt_key)
    rkey = _rubric_key(lib, s)
    rv = lib.live_rubric_version(rkey)
    base = lib.baseline(s.key, live.id)
    judge = lib.judges.get(base.judge_key) if base else None
    jm = judge_model or (judge.judge_model if judge else None) or _default_judge_model()
    jkey = judge.key if judge and judge.judge_model == jm else judge_key_for(rkey, rv.number, jm)
    pictures, video = _makes_pictures(lib, s.prompt_key), _is_video(s.prompt_key)
    if video and model_id == "mock:image":
        model_id = "mock:video"
    resolved = _from_library(live)
    cases = []
    for n, c in enumerate(lib.eval_cases.get(s.key, [])):
        variables = dict(c.inputs.get("variables") or {k: v for k, v in c.inputs.items()
                                                       if k in live.variables})
        rendered = resolved.render(**variables)
        prompt = rendered if isinstance(rendered, str) else "".join(
            p if isinstance(p, str) else p.text for p in rendered)
        req = _gen_request(model_id, prompt, c.inputs, n, video) if pictures else None
        cases.append((c, req, prompt))
    return Plan(s.key, live, rubric_dict(lib, rv), jm, jkey, cases, pictures, video)


def _default_judge_model() -> str:
    from studio.review import checks
    return checks.judge_model()


def judge_key_for(rubric_key: str, rubric_number: int, judge_model: str) -> str:
    slug = "".join(ch if ch.isalnum() or ch in "-." else "-" for ch in judge_model.lower())
    return f"{rubric_key}-v{rubric_number}-{slug}-p{JUDGE_PROMPT_VERSION}"


def case_spec(c: loader.EvalCase, prompt: str) -> str:
    """How the judge names a picture case: the request it was made from and what the case says it must show
    (count, colour, position…), so the judge can check them. Not keyed into the judge recording (the
    generation digest is), so existing recordings replay; re-record to judge against the spec."""
    variables = c.inputs.get("variables") or {}
    must = "; ".join(f"{k}: {v}" for k, v in sorted(variables.items()) if isinstance(v, (str, int, float)))
    return (f"case {c.number}, a picture made for this request: {prompt[:4000]}"
            + (f" (the case asks for {must})" if must else ""))


def run_plan(p: Plan, adapter, ctx: rp.Context, *, provider=None, account=None, record: bool = False,
             text_model: str | None = None) -> list[CaseResult]:
    """Score every case of a plan. `adapter` is the fake adapter in replay mode or a Recorder."""
    from studio.generation.providers import mock as mock_provider
    from studio.llm.base import Request
    from studio.review import checks
    provider = provider or mock_provider.MockProvider()
    if account is None:
        from studio.generation.providers.contract import Account
        account = Account(provider_id=provider.id)
    out = []
    for c, req, prompt in p.cases:
        ctx.set_key, ctx.case, ctx.version = p.set_key, str(c.number), f"v{p.version.label}"
        ctx.prompt_version_id, ctx.rubric_version_id, ctx.gen_digest = p.version.id, p.rubric["version_id"], None
        grid = checks.tiles(float(req.seconds or 5), TILES) if p.video and req is not None else None
        label = f"case {c.number}"
        if req is not None:
            label = case_spec(c, prompt)
            data, ctype, _ = _run_provider(provider, req, account)
            picture = _picture(data, ctype, req, grid, record)
            ctx.gen_digest = rp.generation_digest(req)
        else:
            answer = adapter.complete(Request(feature=TEXT_FEATURE, system="", prompt=prompt,
                                              model=text_model or c.inputs.get("model") or "default"), None)
            picture = None
            ctx.gen_digest = hashlib.sha256(answer.text.encode()).hexdigest()
            label = f"case {c.number}, this text: {answer.text[:4000]}"
        s = _judge(adapter, p.rubric, label, p.judge_model, picture, grid)
        out.append(CaseResult(str(c.number), round(float(s["score"]), 4), bool(s["passed"]),
                              bool(c.inputs.get("critical")), s["criteria"]))
    return out


def compare(p: Plan, results: list[CaseResult], baseline: loader.EvalBaseline | None) -> SetResult:
    r = SetResult(p.set_key, p.version.prompt_key, version=f"v{p.version.label}", version_id=p.version.id,
                  cases=len(results), results=results)
    r.mean = round(sum(x.score for x in results) / len(results), 4) if results else 0.0
    r.passed = sum(1 for x in results if x.passed)
    if baseline is None:
        r.status = "no_baseline"
        r.message = (f"{p.set_key}: no baseline for {p.version.prompt_key} v{p.version.label}; record one with "
                     f"`{rp.RECORD_COMMAND.format(set=p.set_key)}`")
        return r
    r.baseline_mean, r.baseline_passed, r.tolerance = baseline.mean, baseline.passed, baseline.tolerance
    old = baseline.per_case or {}
    newly_failing_critical = []
    for x in results:
        b = old.get(x.case)
        if b is None or abs(float(b.get("score", 0)) - x.score) > 1e-6 or bool(b.get("passed")) != x.passed:
            r.changed_cases.append({"case": x.case, "before": b.get("score") if b else None, "after": x.score,
                                    "passed_before": b.get("passed") if b else None, "passed_after": x.passed})
        if b and b.get("passed") and not x.passed and (x.critical or b.get("critical")):
            newly_failing_critical.append(x.case)
    drop = baseline.mean - r.mean
    reasons = []
    if drop > baseline.tolerance + 1e-9:
        reasons.append(f"mean fell from {baseline.mean:.4f} to {r.mean:.4f} (tolerance {baseline.tolerance})")
    if newly_failing_critical:
        reasons.append(f"critical case{'s' if len(newly_failing_critical) > 1 else ''} "
                       f"{', '.join(newly_failing_critical)} now fail{'' if len(newly_failing_critical) > 1 else 's'}")
    if reasons:
        r.status = "fail"
        changed = ", ".join(f"case {c['case']} {c['before']} → {c['after']}" for c in r.changed_cases)
        r.message = (f"{p.set_key} on {p.version.prompt_key} v{p.version.label}: " + "; ".join(reasons)
                     + (f". Changed: {changed}" if changed else ""))
    else:
        r.message = f"{p.set_key} on {p.version.prompt_key} v{p.version.label}: mean {r.mean:.4f} " \
                    f"(baseline {baseline.mean:.4f})"
    return r


def run(*, sets: list[str] | None = None, directory: pathlib.Path | None = None,
        recordings: pathlib.Path | None = None) -> list[SetResult]:
    """Replay every shipped set (or `sets`) and compare with its baseline. No model is called."""
    directory = directory or tool.library_dir()
    lib = loader.load(tool.sqlite_path(directory))
    root = recordings or recordings_dir(directory)
    out = []
    for key, s in sorted(lib.eval_sets.items()):
        if sets and key not in sets:
            continue
        if not s.prompt_key:
            out.append(SetResult(key, None, status="no_prompt",
                                 message=f"{key}: names no prompt; its cases are checked by their own tests"))
            continue
        p = plan(lib, s)
        with rp.replaying(root) as replayer:
            from studio.llm.fake import FAKE
            try:
                results = run_plan(p, FAKE, replayer.ctx)
            except rp.MissingRecording as e:
                out.append(SetResult(key, s.prompt_key, version=f"v{p.version.label}", version_id=p.version.id,
                                     status="missing_recording", message=str(e)))
                continue
        out.append(compare(p, results, lib.baseline(key, p.version.id)))
    return out


def report(results: list[SetResult], path: pathlib.Path | None) -> dict[str, Any]:
    body = {"ok": all(r.ok for r in results), "generated_at": dt.datetime.now(dt.UTC).isoformat(),
            "sets": [{k: v for k, v in dataclasses.asdict(r).items() if k != "results"}
                     | {"cases_detail": [dataclasses.asdict(c) for c in r.results]} for r in results]}
    if path is not None:
        pathlib.Path(path).write_text(json.dumps(body, indent=1, sort_keys=True, default=str) + "\n",
                                      encoding="utf-8")
    return body


def summary(results: list[SetResult]) -> str:
    lines = [f"{'ok  ' if r.ok else 'FAIL'} {r.message}" for r in results]
    bad = sum(1 for r in results if not r.ok)
    lines.append(f"{len(results)} set(s), {bad} failing" if bad else f"{len(results)} set(s), all pass")
    return "\n".join(lines)


# --- record mode (2.3) ------------------------------------------------------------------------------------

@dataclasses.dataclass
class Quote:
    generation_usd: Decimal
    judge_usd: Decimal
    outputs: int
    lines: list[str]

    @property
    def total_usd(self) -> Decimal:
        return self.generation_usd + self.judge_usd


def provider_account(provider_id: str):
    """The provider and an account built from the environment (STUDIO_RECORD_ACCOUNT_CONFIG JSON and
    STUDIO_RECORD_ACCOUNT_SECRET); the mock provider needs neither."""
    from studio.generation.providers import registry
    from studio.generation.providers.contract import Account
    provider = registry.get(provider_id)
    if provider is None:
        raise ValueError(f"no generation provider {provider_id!r}")
    cfg = json.loads(os.environ.get("STUDIO_RECORD_ACCOUNT_CONFIG") or "{}")
    return provider, Account(provider_id=provider_id, config=cfg,
                             secret=os.environ.get("STUDIO_RECORD_ACCOUNT_SECRET") or None)


def quote(plans: list[Plan], provider, account) -> Quote:
    from studio.learning import evals as learning_evals
    from studio.llm import estimate as llm_estimate
    gen, judge, lines, n = Decimal(0), Decimal(0), [], 0
    for p in plans:
        g = j = Decimal(0)
        for c, req, prompt in p.cases:
            n += 1
            if req is not None:
                est = asyncio.run(provider.estimate(req, account))
                g += Decimal(str(est.cost_usd))
            else:
                g += llm_estimate.estimate(TEXT_FEATURE, c.inputs.get("model") or "default", len(prompt)).cost_usd
            j += llm_estimate.estimate(JUDGE_FEATURE, p.judge_model,
                                       len(learning_evals.judge_prompt(p.rubric, "case", None))).cost_usd
        gen, judge = gen + g, judge + j
        lines.append(f"{p.set_key} ({p.version.prompt_key} v{p.version.label}): {len(p.cases)} case(s), "
                     f"generation ${g:.2f}, judge ${j:.2f} on {p.judge_model}")
    return Quote(gen, judge, n, lines)


def record(*, sets: list[str], provider_id: str, model_id: str | None = None, yes: bool = False,
           ask: Callable[[str], str] | None = None, directory: pathlib.Path | None = None,
           recordings: pathlib.Path | None = None, adapter=None, tolerance: float = TOLERANCE,
           out: Callable[[str], None] = print) -> list[SetResult] | None:
    """Quote, ask, then record answers and a new baseline per set. Returns None when not approved."""
    directory = directory or tool.library_dir()
    lib = loader.load(tool.sqlite_path(directory))
    root = recordings or recordings_dir(directory)
    provider, account = provider_account(provider_id)
    if model_id is None:
        model_id = next((m.model_id for m in provider.models() if m.kind == "image"), "mock:image")
    chosen = [lib.eval_sets[k] for k in sets if k in lib.eval_sets and lib.eval_sets[k].prompt_key]
    missing = [k for k in sets if k not in lib.eval_sets]
    if missing:
        raise ValueError(f"no shipped eval set {', '.join(missing)}")
    # the judge asked for now, never the old baseline's (a placeholder judged by `fake` would pin it forever)
    plans = [plan(lib, s, model_id=model_id, judge_model=_default_judge_model()) for s in chosen]
    q = quote(plans, provider, account)
    out("Quote for recording:")
    for line in q.lines:
        out("  " + line)
    out(f"  total ${q.total_usd:.2f} for {q.outputs} output(s) (generation ${q.generation_usd:.2f}, "
        f"judge ${q.judge_usd:.2f})")
    if not yes:
        answer = (ask or input)("Record now and spend this? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            out("Not recorded: nothing was spent or written.")
            return None
    if adapter is None:
        from studio.llm.gateway import get_adapter
        adapter = get_adapter()
    rows = tool.load_rows(directory)
    results = []
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    for p in plans:
        rec = rp.Recorder(root, adapter)
        case_results = run_plan(p, rec, rec.ctx, provider=provider, account=account, record=True)
        r = compare(p, case_results, None)
        r.status, r.message = "pass", f"{p.set_key}: recorded {len(rec.written)} answer(s), mean {r.mean:.4f}"
        results.append(r)
        if p.judge_key not in {j["key"] for j in rows["judges"]}:
            rows["judges"].append({"key": p.judge_key, "judge_model": p.judge_model,
                                   "judge_prompt_version": JUDGE_PROMPT_VERSION,
                                   "rubric_version_id": p.rubric["version_id"], "calibration": None,
                                   "created_at": now})
        rows["eval_baselines"].append({
            "id": str(uuid.uuid4()), "set_key": p.set_key, "prompt_version_id": p.version.id,
            "rubric_version_id": p.rubric["version_id"], "judge_key": p.judge_key, "mean": r.mean,
            "passed": r.passed, "cases": r.cases, "tolerance": float(tolerance), "recorded_at": now,
            "recorded_by": f"record --provider {provider_id}",
            "per_case": jtext({x.case: {"score": x.score, "passed": x.passed, "critical": x.critical}
                               for x in case_results})})
        out(r.message)
    tool.save(rows, directory)
    loader.clear_cache()
    return results
