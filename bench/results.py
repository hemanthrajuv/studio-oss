# SPDX-License-Identifier: AGPL-3.0-or-later
"""The results writer: items.jsonl, summary.json (paired bootstrap interval of the lift) and method.md per run,
and docs/benchmarks/index.md generated from every run's summary. A run where Studio scores lower is written and
listed exactly like any other."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
from decimal import Decimal
from typing import Any

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
RESULTS = HERE / "results"
DOCS = HERE.parent / "docs" / "benchmarks" / "index.md"
RESAMPLES = 10_000
BOOTSTRAP_SEED = 0
SAMPLES_PER_ARM = 1   # pictures scored per item and arm (GenEval's paper uses 4 per prompt)


def slug(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-." else "-" for ch in text.lower()).strip("-")


def run_dir(benchmark: str, model: str, when: dt.date | None = None, root: pathlib.Path | None = None) -> pathlib.Path:
    when = when or dt.datetime.now(dt.UTC).date()
    return (root or RESULTS) / f"{when.isoformat()}-{slug(benchmark)}-{slug(model)}"


def paired_bootstrap(plain: list[float], studio: list[float], *, resamples: int = RESAMPLES,
                     seed: int = BOOTSTRAP_SEED) -> dict[str, Any]:
    """Mean lift (studio - plain) with a 95% percentile interval from resampling items, pairs kept together."""
    if len(plain) != len(studio) or not plain:
        raise ValueError("a paired bootstrap needs the same, non-zero number of plain and studio scores")
    diffs = np.asarray(studio, dtype=float) - np.asarray(plain, dtype=float)
    rng = np.random.default_rng(seed)
    means = diffs[rng.integers(0, len(diffs), size=(resamples, len(diffs)))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": round(float(diffs.mean()), 4), "ci95": [round(float(lo), 4), round(float(hi), 4)],
            "resamples": resamples, "seed": seed, "method": "paired percentile bootstrap over items"}


def verdict(lift: dict[str, Any]) -> str:
    lo, hi = lift["ci95"]
    if lo > 0:
        return "Studio higher"
    if hi < 0:
        return "Studio lower"
    return "no clear difference"


def summarise(rows: list[dict[str, Any]], facts: dict[str, Any], estimate_usd: Decimal | float | None) -> dict[str, Any]:
    plain = [float(r["plain"]["score"]) for r in rows]
    studio = [float(r["studio"]["score"]) for r in rows]
    lift = paired_bootstrap(plain, studio)
    cost = sum(r["plain"]["cost_usd"] + r["studio"]["cost_usd"] + r["studio"].get("judge_cost_usd", 0) for r in rows)
    return {**facts, "items": len(rows), "samples_per_arm": SAMPLES_PER_ARM,
            "means": {"plain": round(sum(plain) / len(plain), 4), "studio": round(sum(studio) / len(studio), 4)},
            "lift": lift, "verdict": verdict(lift),
            "retries": {"total": sum(r["studio"]["retries"] for r in rows),
                        "items_retried": sum(1 for r in rows if r["studio"]["retries"])},
            "cost_usd": {"estimate_max": float(estimate_usd) if estimate_usd is not None else None,
                         "actual": round(cost, 4)}}


def method(s: dict[str, Any]) -> str:
    b, st, se = s["benchmark"], s["studio"], s["settings"]
    presets = ", ".join(f"{p['key']} ({p['pack_version']})" for p in st["presets"]) or "none"
    return f"""<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# {b['key']} on {s['model']}: method

- **Benchmark:** {b['name']}, {b['version']} ({b['source_url']}); licence: {b['licence']}
- **Scorer:** {b['scorer']} (harness adapter `{s['adapter']}`, {s['scorer_version']})
- **Register check:** {b['checked_on']} by {b['checked_by']}
- **Model:** `{s['model']}` through the `{s['provider']}` provider; {se['width']}x{se['height']}, extra settings
  `{json.dumps(se['params'], sort_keys=True)}`
- **Studio:** commit `{st['commit']}`
- **Run:** {s['started_at']} to {s['finished_at']}, {s['items']} item(s)

## Arms

Each item is generated twice with the same model, seed and settings, and **{s['samples_per_arm']} picture per
arm is scored** (a benchmark's own protocol may score more, e.g. GenEval's paper uses 4 per prompt). Item *n*
uses seed {se['first_seed']} + *n*.

- **Plain:** the benchmark's own prompt, sent as is.
- **Studio:** the library prompt `{st['prompt_key']}` {st['prompt_version']} (`{st['prompt_version_id']}`)
  rendered with the item, then prompt assembly with the preset chips {presets}. The evals judge
  (`{st['judge_model']}`) reviews each Studio picture against the rubric `{st['rubric']['key']}`
  v{st['rubric']['version']}; a failing picture is made again with seed + k x {se['retry_seed_step']:,}, up to
  {se['max_retries']} retries, and the first passing picture (else the best judged) is the one scored. The
  prompts sent are in `items.jsonl`.

Both arms are scored by the benchmark's scorer, never by Studio's judge.

## Results

- {s['items']} item(s), {s['samples_per_arm']} scored picture per arm
- Plain mean {s['means']['plain']}, Studio mean {s['means']['studio']}
- Lift (Studio - plain) {s['lift']['mean']}, 95% interval [{s['lift']['ci95'][0]}, {s['lift']['ci95'][1]}]
  ({s['lift']['method']}, {s['lift']['resamples']:,} resamples, seed {s['lift']['seed']}): **{s['verdict']}**
- Retries: {s['retries']['total']} over {s['retries']['items_retried']} item(s)
- Cost: ${s['cost_usd']['actual']:.2f} (estimate accepted before the run: up to
  {'$%.2f' % s['cost_usd']['estimate_max'] if s['cost_usd']['estimate_max'] is not None else 'n/a'})

## Repeat it

    uv run --project apps/api python -m bench run {b['key']} --model {s['model']} --limit {s['items']} \\
        --studio-prompt {st['prompt_key']}{''.join(' --preset ' + p['key'] for p in st['presets'])} \\
        --max-retries {se['max_retries']} --seed {se['first_seed']} --yes

at commit `{st['commit']}`. Per-item scores, prompts, seeds, retries and costs are in `items.jsonl`; totals are
in `summary.json`.
"""


def write(out_dir: pathlib.Path, rows: list[dict[str, Any]], facts: dict[str, Any],
          estimate_usd: Decimal | float | None) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "items.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    s = summarise(rows, facts, estimate_usd)
    (out_dir / "summary.json").write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")
    (out_dir / "method.md").write_text(method(s))
    return s


def _rel(target: pathlib.Path, start: pathlib.Path) -> str:
    import os
    return pathlib.Path(os.path.relpath(target, start)).as_posix()


def index(results: pathlib.Path | None = None, docs: pathlib.Path | None = None) -> str:
    """docs/benchmarks/index.md from every summary under the results folder, newest first, none left out."""
    results, docs = results or RESULTS, docs or DOCS
    runs = []
    for f in sorted(results.glob("*/summary.json")) if results.exists() else []:
        runs.append((f.parent, json.loads(f.read_text())))
    runs.sort(key=lambda r: (r[1].get("started_at") or "", r[0].name), reverse=True)
    lines = ["<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->",
             "<!-- Generated by `python -m bench publish` from bench/results/*/summary.json; do not edit. -->",
             "# Benchmarks", "",
             "Does the same model score higher when it is driven through Studio than with a plain prompt? Each run "
             "below sends every benchmark item twice with the same model, seed and settings: once with the "
             "benchmark's own prompt, once through Studio (library prompt, preset chips and a rubric retry). Both "
             "pictures are scored by the benchmark's own scorer. Lift is Studio minus plain, with a 95% paired "
             "bootstrap interval. Every run is listed, including runs where Studio scores lower. \"Samples per arm\" is "
             "how many pictures were scored per item and arm; it can be fewer than the benchmark's own protocol "
             "(GenEval's paper scores 4 per prompt), so compare numbers only with the same count.", "",
             "Benchmarks are run only after their name, version and licence are verified in "
             "[bench/register.yaml](../../bench/register.yaml).", ""]
    if not runs:
        lines += ["No runs are published yet.", ""]
    else:
        lines += ["| Run | Benchmark | Model | Items | Samples per arm | Plain | Studio | Lift (95% interval) | Result | Raw files |",
                  "|---|---|---|---:|---:|---:|---:|---|---|---|"]
        for folder, s in runs:
            rel = _rel(folder, docs.parent)
            lo, hi = s["lift"]["ci95"]
            lines.append(f"| {folder.name} | {s['benchmark']['key']} ({s['benchmark']['version'].split(' ')[0]}) "
                         f"| `{s['model']}` | {s['items']} | {s.get('samples_per_arm', 1)} | {s['means']['plain']} | {s['means']['studio']} "
                         f"| {s['lift']['mean']:+} [{lo:+}, {hi:+}] | {s['verdict']} "
                         f"| [items]({rel}/items.jsonl) · [summary]({rel}/summary.json) · [method]({rel}/method.md) |")
        lines.append("")
    return "\n".join(lines)


def publish(results: pathlib.Path | None = None, docs: pathlib.Path | None = None) -> pathlib.Path:
    docs = docs or DOCS
    docs.parent.mkdir(parents=True, exist_ok=True)
    docs.write_text(index(results, docs))
    return docs
