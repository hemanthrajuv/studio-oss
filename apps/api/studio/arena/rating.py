# SPDX-License-Identifier: AGPL-3.0-or-later
"""Arena ratings (evals-and-arena 5.4): Bradley-Terry by the MM algorithm over decisive votes, on an Elo-like
scale (mean 1000, 400/ln 10 per unit of log strength), with 95% intervals from 500 bootstrap resamples of the
votes, and the significance rule for a win of one contender over another."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

SCALE = 400 / math.log(10)
BASE = 1000.0
RESAMPLES = 500
PRIOR = 0.1      # a small pseudo-win each, so a contender with no wins keeps a finite rating
ITERS = 200


@dataclass
class Fit:
    ids: list[str]
    rating: dict[str, float]
    ci: dict[str, tuple[float, float]]
    diff_ci: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    samples: np.ndarray | None = None


def mm(wins: np.ndarray) -> np.ndarray:
    """Strengths from a k x k matrix wins[i, j] = times i beat j; log-strengths centred on zero."""
    k = wins.shape[0]
    n = wins + wins.T
    w = wins.sum(axis=1) + PRIOR
    p = np.ones(k)
    for _ in range(ITERS):
        denom = (n / (p[:, None] + p[None, :])).sum(axis=1)
        new = np.where(denom > 0, w / np.where(denom > 0, denom, 1), p)
        new = new / math.exp(np.log(new).mean())
        if np.max(np.abs(new - p)) < 1e-10:
            p = new
            break
        p = new
    lp = np.log(p)
    return lp - lp.mean()


def ratings_of(lp: np.ndarray) -> np.ndarray:
    return BASE + SCALE * lp


def matrix(ids: list[str], votes: list[tuple[str, str]]) -> np.ndarray:
    ix = {c: i for i, c in enumerate(ids)}
    m = np.zeros((len(ids), len(ids)))
    for w, l in votes:
        m[ix[w], ix[l]] += 1
    return m


def fit(ids: list[str], votes: list[tuple[str, str]], seed: int = 1, resamples: int = RESAMPLES) -> Fit:
    """votes = (winner id, loser id) for each decisive vote."""
    ids = list(ids)
    r = ratings_of(mm(matrix(ids, votes)))
    rng = np.random.default_rng(seed)
    ix = {c: i for i, c in enumerate(ids)}
    pairs = np.array([(ix[w], ix[l]) for w, l in votes], dtype=int).reshape(-1, 2)
    samples = np.zeros((resamples, len(ids)))
    for b in range(resamples):
        m = np.zeros((len(ids), len(ids)))
        if len(pairs):
            pick = pairs[rng.integers(0, len(pairs), len(pairs))]
            np.add.at(m, (pick[:, 0], pick[:, 1]), 1)
        samples[b] = ratings_of(mm(m))
    lo, hi = np.percentile(samples, 2.5, axis=0), np.percentile(samples, 97.5, axis=0)
    f = Fit(ids, {c: float(r[i]) for i, c in enumerate(ids)},
            {c: (float(lo[i]), float(hi[i])) for i, c in enumerate(ids)}, samples=samples)
    for i, a in enumerate(ids):
        for j, b in enumerate(ids):
            if i != j:
                d = samples[:, i] - samples[:, j]
                f.diff_ci[(a, b)] = (float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5)))
    return f


def win_probability(r_a: float, r_b: float) -> float:
    return 1 / (1 + 10 ** ((r_b - r_a) / 400))


@dataclass
class Significance:
    significant: bool
    direct_votes: int
    voters: int
    needed_votes: int
    needed_voters: int
    diff: float
    diff_ci: tuple[float, float]
    shortfall: list[str]


def significance(f: Fit, a: str, b: str, direct: list[tuple[str, str, str]], *, min_votes: int,
                 min_voters: int) -> Significance:
    """Is a's lead over b significant? direct = (winner, loser, voter) of decisive votes between a and b."""
    mine = [v for v in direct if {v[0], v[1]} == {a, b}]
    voters = len({v[2] for v in mine})
    lo, hi = f.diff_ci[(a, b)]
    short = []
    if not lo > 0:
        short.append("the interval of the rating difference includes zero")
    if len(mine) < min_votes:
        short.append(f"{len(mine)} of {min_votes} decisive votes between them")
    if voters < min_voters:
        short.append(f"{voters} of {min_voters} distinct voters")
    return Significance(not short, len(mine), voters, min_votes, min_voters, f.rating[a] - f.rating[b], (lo, hi),
                        short)
