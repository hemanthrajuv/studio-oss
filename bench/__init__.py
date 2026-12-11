# SPDX-License-Identifier: AGPL-3.0-or-later
"""Studio's benchmark harness (open-source-release 8.1-8.3).

Runs a public benchmark twice per item with the same model, seed and settings: once with the benchmark's plain
prompt and once through Studio (the library's live prompt, preset chips from installed packs, and a rubric
retry). It scores both arms with the benchmark's own scorer and publishes raw per-item scores, the paired lift
with a bootstrap interval, and the method, whether Studio wins or not.

    python -m bench register
    python -m bench run <benchmark> --model <model id> [--limit N] [--yes]
    python -m bench publish

Run it with the API's environment from the repository root: `uv run --project apps/api python -m bench ...`.
"""
