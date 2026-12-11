# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drift (evals-and-arena 3.3): is a monitor run significantly worse than its baseline run on the same cases?

The paired bootstrap resamples the per-case score differences (run minus baseline, cases both runs scored);
drift is when the whole 95% interval of the mean difference lies below `-tolerance`.
"""
from __future__ import annotations

import random
from typing import Any

RESAMPLES = 2000


def paired_bootstrap(diffs: list[float], *, resamples: int = RESAMPLES, seed: int = 7) -> tuple[float, float]:
    if not diffs:
        return 0.0, 0.0
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    return means[int(0.025 * resamples)], means[min(resamples - 1, int(0.975 * resamples))]


def check(run: dict[str, float], baseline: dict[str, float], tolerance: float) -> dict[str, Any]:
    """`run` and `baseline` map case id to score."""
    cases = sorted(set(run) & set(baseline))
    diffs = [run[c] - baseline[c] for c in cases]
    lo, hi = paired_bootstrap(diffs)
    mean = lambda xs: round(sum(xs) / len(xs), 4) if xs else None  # noqa: E731
    return {"drift": bool(cases) and hi < -tolerance, "cases": len(cases),
            "run_mean": mean([run[c] for c in cases]), "baseline_mean": mean([baseline[c] for c in cases]),
            "difference": mean(diffs), "interval": [round(lo, 4), round(hi, 4)], "tolerance": tolerance}
