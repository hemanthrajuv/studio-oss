<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Benchmarks

Does the same model score higher through Studio than with a plain prompt? The harness runs every item of a
public benchmark twice, with the same model, seed and settings: once with the benchmark's prompt as is and once
through Studio (the library's live prompt, preset chips from installed packs, and a rubric retry by the evals
judge). It scores both arms with the benchmark's own scorer and publishes the per-item scores, the lift with a 95%
paired bootstrap interval, and the method, whether Studio wins or not. Results are listed in
[docs/benchmarks/](../docs/benchmarks/index.md).

From the repository root:

    uv run --project apps/api python -m bench register                 # what is registered, and checked when
    uv run --project apps/api python -m bench run geneval --model <id> --limit 50
                                                                       # prints the estimate; add --yes to run
    uv run --project apps/api python -m bench publish                  # regenerate docs/benchmarks/index.md

- `register.yaml`: every benchmark's name, exact version, source, licence and scorer, and who checked them on
  which date. A run of an entry without `checked_on` and `checked_by` is refused.
- A run prints its estimate (generation, judge, GPU time, counting every possible retry) and generates nothing
  without `--yes`.
- Output: `results/<date>-<benchmark>-<model>/` with `items.jsonl` (both scores, prompts, seeds, retries and cost
  per item), `summary.json` and `method.md`. Pictures go to `images/` there and are not committed.
- GenEval's Studio arm uses the library prompt `image.object-scene` and the rubric `object-scene-basics`,
  with variables from GenEval's own metadata (`object_scene.py`); the same code writes the library's
  `object-scene` eval set. The ArcFace cast-set entry is unchecked (non-commercial weights), so it is refused.
- GenEval runs from a local checkout of the pinned commit (`--data` or `BENCH_GENEVAL_DIR`) with its own
  environment for the scorer (`BENCH_GENEVAL_PYTHON`, `BENCH_GENEVAL_MODELS`); the harness downloads nothing.

Tests use the mock provider, a scripted judge and `fixtures/tiny` (five items, deterministic scorer), with the
network closed: `STUDIO_ENV=test uv run --project apps/api pytest bench/tests`.
