# SPDX-License-Identifier: AGPL-3.0-or-later
"""The paired runner: every item through a plain arm and a Studio arm, same model, seed and settings.

Plain arm: the benchmark's prompt as is. Studio arm: the library's live prompt (rendered with the item's
variables), the chosen preset chips from installed packs (prompt assembly as on a shot), and a rubric retry: the
evals judge reviews each Studio picture against the live keyframe rubric, and a failing picture is made again
with the next seed, up to `max_retries` times. Both arms go through the generation provider contract. Nothing is
generated before an estimate has been accepted (`yes`).
"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import pathlib
import subprocess
from decimal import Decimal
from typing import Any, Callable

from bench import adapters as ad
from bench.register import Entry

JUDGE_FEATURE = "evals.score"   # the evals judge (studio.learning.evals.FEATURE), same rubric schema
RETRY_SEED_STEP = 1_000_000   # retry k of an item uses seed + k * step, so retries never reuse another item's seed
REPO = pathlib.Path(__file__).resolve().parent.parent


class NotApproved(RuntimeError):
    """The estimate was not accepted, so nothing was generated."""


@dataclasses.dataclass
class Case:
    item: ad.Item
    seed: int
    plain_prompt: str
    studio_prompt: str
    chips: list[dict[str, Any]]


@dataclasses.dataclass
class Plan:
    entry: Entry
    adapter: ad.Adapter
    model_id: str
    provider_id: str
    width: int
    height: int
    params: dict[str, Any]
    max_retries: int
    prompt_key: str
    prompt_version: Any          # studio.library.loader.PromptVersion
    rubric: dict[str, Any]
    judge_model: str
    presets: list[Any]           # studio.generation.presets.Chip
    cases: list[Case]

    def request(self, prompt: str, seed: int):
        from studio.generation.providers.contract import GenRequest
        return GenRequest(model_id=self.model_id, operation="image.generate", prompt=prompt, seed=seed,
                          width=self.width, height=self.height, params=dict(self.params))


@dataclasses.dataclass
class Estimate:
    generation_usd: Decimal
    judge_usd: Decimal
    gpu_seconds: float
    outputs: int
    lines: list[str]

    @property
    def total_usd(self) -> Decimal:
        return self.generation_usd + self.judge_usd


def _library():
    from studio.library import loader, tool
    return loader.load(tool.sqlite_path(tool.library_dir()))


def plan(entry: Entry, adapter: ad.Adapter, *, model_id: str, provider_id: str | None = None,
         limit: int | None = None, data: pathlib.Path | None = None, presets: list[str] | None = None,
         studio_prompt: str | None = None, seed: int = 1000, width: int = 1024, height: int = 1024,
         params: dict[str, Any] | None = None, max_retries: int = 2, judge_model: str | None = None,
         lib=None) -> Plan:
    from studio.evals.offline import rubric_dict
    from studio.generation import presets as preset_mod
    from studio.generation import prompt as prompt_mod
    from studio.prompts.resolve import _from_library
    from studio.review import checks

    lib = lib or _library()
    key = studio_prompt or adapter.studio_prompt
    if not key:
        raise ValueError(f"{entry.key}: say which library prompt the Studio arm uses (--studio-prompt <key>)")
    if key not in lib.prompts:
        raise ValueError(f"the library has no prompt {key!r}")
    live = lib.live_prompt_version(key)
    resolved = _from_library(live)

    installed = {c.key: c for c in preset_mod.load().chips}
    wanted = list(presets if presets is not None else adapter.default_presets)
    unknown = [k for k in wanted if k not in installed]
    if unknown:
        raise ValueError(f"no installed preset {', '.join(unknown)}")
    chosen = preset_mod.normalise([installed[k] for k in wanted])

    rv = lib.live_rubric_version(adapter.rubric)
    cases = []
    for n, item in enumerate(adapter.items(data, limit)):
        given = adapter.variables(item)
        missing = [v for v in live.variables if not str(given.get(v) or "").strip()]
        if missing:
            raise ValueError(f"{entry.key} item {item.id} cannot fill {key} ({', '.join(missing)}): pick a "
                             "library prompt that fits the benchmark's scenes with --studio-prompt")
        rendered = resolved.render(**{v: given[v] for v in live.variables})
        text = rendered if isinstance(rendered, str) else "".join(
            p if isinstance(p, str) else p.text for p in rendered)
        assembled = prompt_mod.assemble(shot_prompt=text, chips=chosen)
        cases.append(Case(item=item, seed=seed + n, plain_prompt=item.prompt, studio_prompt=assembled.prompt,
                          chips=assembled.chips))
    return Plan(entry=entry, adapter=adapter, model_id=model_id,
                provider_id=provider_id or model_id.split(":", 1)[0], width=width, height=height,
                params=dict(params or {}), max_retries=max_retries, prompt_key=key, prompt_version=live,
                rubric=rubric_dict(lib, rv), judge_model=judge_model or checks.judge_model(), presets=chosen,
                cases=cases)


def estimate(p: Plan, provider, account, *, judge_source: str | None = None) -> Estimate:
    """The most a run can cost: plain once, Studio and its judge up to 1 + max_retries times per item."""
    from studio.learning import evals as learning_evals
    from studio.llm import estimate as llm_estimate
    tries = 1 + p.max_retries
    gen, gpu = Decimal(0), 0.0
    for c in p.cases:
        for prompt, times in ((c.plain_prompt, 1), (c.studio_prompt, tries)):
            est = asyncio.run(provider.estimate(p.request(prompt, c.seed), account))
            gen += Decimal(str(est.cost_usd)) * times
            gpu += float(est.gpu_seconds or 0) * times
    per_judge = llm_estimate.estimate(JUDGE_FEATURE, p.judge_model,
                                      len(learning_evals.judge_prompt(p.rubric, "picture", None)),
                                      source=judge_source).cost_usd
    judge = per_judge * len(p.cases) * tries
    outputs = len(p.cases) * (1 + tries)
    lines = [f"{p.entry.key} ({p.entry.version}) on {p.model_id}: {len(p.cases)} item(s) x 2 arms, "
             f"Studio arm up to {p.max_retries} retr{'y' if p.max_retries == 1 else 'ies'}",
             f"  generation up to ${gen:.2f} for up to {outputs} picture(s), GPU up to {gpu / 3600:.2f} h",
             f"  judge up to ${judge:.2f} on {p.judge_model}"]
    return Estimate(gen, judge, gpu, outputs, lines)


def _generate(provider, req, account) -> tuple[bytes, float]:
    from studio.generation.providers.contract import RunContext

    async def go():
        h = await provider.generate(req, account, RunContext())
        for _ in range(3600):
            st = await provider.status(h, account)
            if st.state == "succeeded":
                out = st.outputs[0]
                return (out.data if out.data is not None else b""), float(st.cost_usd or 0)
            if st.state in ("failed", "cancelled"):
                raise RuntimeError(f"generation {st.state}: {st.error or ''}")
            await asyncio.sleep(1 if provider.id != "mock" else 0)
        raise TimeoutError("generation did not finish")
    return asyncio.run(go())


def _judge(llm, p: Plan, label: str, picture: bytes) -> tuple[dict[str, Any], float]:
    import jsonschema

    from studio.learning import evals as learning_evals
    from studio.llm.base import ImageInput, Request
    from studio.review import checks
    req = Request(feature=JUDGE_FEATURE, system=learning_evals.SYSTEM,
                  prompt=learning_evals.judge_prompt(p.rubric, label, None), model=p.judge_model,
                  schema=checks.schema_for(p.rubric),
                  images=(ImageInput(media_id="bench", media_type="image/png", data=picture),))
    result = llm.complete(req, None)
    jsonschema.validate(result.data, req.schema)
    return checks.score(p.rubric, result.data or {}, None), float(result.cost_usd or 0)


def studio_commit() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "apps", "bench", "packs"], cwd=REPO,
                               capture_output=True, text=True, check=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def run(p: Plan, provider, account, llm, out_dir: pathlib.Path, *, yes: bool,
        log: Callable[[str], None] = print) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate, judge and score every case. Returns the item rows and the run facts for the results writer."""
    if not yes:
        raise NotApproved("the estimate was not accepted (--yes); nothing was generated")
    started = dt.datetime.now(dt.UTC)
    images = out_dir / "images"
    images.mkdir(parents=True, exist_ok=True)
    pictures: ad.Pictures = {}
    rows: list[dict[str, Any]] = []
    for c in p.cases:
        data, plain_cost = _generate(provider, p.request(c.plain_prompt, c.seed), account)
        pictures[(c.item.id, ad.PLAIN)] = images / f"{c.item.id}-plain.png"
        pictures[(c.item.id, ad.PLAIN)].write_bytes(data)

        attempts, best, studio_cost, judge_cost = [], None, 0.0, 0.0
        for k in range(1 + p.max_retries):
            seed = c.seed + k * RETRY_SEED_STEP
            data, cost = _generate(provider, p.request(c.studio_prompt, seed), account)
            studio_cost += cost
            verdict, jcost = _judge(llm, p, f"item {c.item.id}, attempt {k + 1}; it was asked for: "
                                    f"{c.studio_prompt}", data)
            judge_cost += jcost
            attempt = {"seed": seed, "judge_score": round(float(verdict["score"]), 4),
                       "passed": bool(verdict["passed"])}
            attempts.append(attempt)
            if best is None or attempt["judge_score"] > best[0]["judge_score"]:
                best = (attempt, data)
            if attempt["passed"]:
                best = (attempt, data)
                break
        assert best is not None
        pictures[(c.item.id, ad.STUDIO)] = images / f"{c.item.id}-studio.png"
        pictures[(c.item.id, ad.STUDIO)].write_bytes(best[1])
        rows.append({"id": c.item.id, "seed": c.seed,
                     "plain": {"prompt": c.plain_prompt, "cost_usd": round(plain_cost, 6)},
                     "studio": {"prompt": c.studio_prompt, "chips": c.chips, "retries": len(attempts) - 1,
                                "attempts": attempts, "kept_seed": best[0]["seed"],
                                "cost_usd": round(studio_cost, 6), "judge_cost_usd": round(judge_cost, 6)}})
        log(f"  {c.item.id}: studio {len(attempts)} attempt(s)")

    scores = p.adapter.score(pictures, out_dir / "work", {c.item.id: c.item for c in p.cases})
    for r in rows:
        r["plain"]["score"] = scores[(r["id"], ad.PLAIN)]
        r["studio"]["score"] = scores[(r["id"], ad.STUDIO)]
        r["lift"] = round(r["studio"]["score"] - r["plain"]["score"], 4)
        r["plain"]["picture"] = f"images/{r['id']}-plain.png"
        r["studio"]["picture"] = f"images/{r['id']}-studio.png"

    facts = {"benchmark": p.entry.row(), "adapter": p.adapter.key, "scorer_version": p.adapter.scorer_version,
             "model": p.model_id, "provider": p.provider_id,
             "settings": {"width": p.width, "height": p.height, "params": p.params, "first_seed": p.cases[0].seed
                          if p.cases else None, "max_retries": p.max_retries,
                          "retry_seed_step": RETRY_SEED_STEP},
             "studio": {"commit": studio_commit(), "prompt_key": p.prompt_key,
                        "prompt_version": f"v{p.prompt_version.label}", "prompt_version_id": str(p.prompt_version.id),
                        "rubric": {"key": p.rubric["key"], "version": p.rubric["version"]},
                        "judge_model": p.judge_model,
                        "presets": [{"key": c.key, "pack_version": c.pack_version} for c in p.presets]},
             "started_at": started.isoformat(timespec="seconds"),
             "finished_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds")}
    return rows, facts
