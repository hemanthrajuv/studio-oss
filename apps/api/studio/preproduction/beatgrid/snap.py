# SPDX-License-Identifier: AGPL-3.0-or-later
"""Snap shot lengths to the project's beat grid.

Film time 0 is `offset` seconds into the song. Walking the shots in film order, each cut (the end of
a shot) moves to the nearest downbeat ("bars") or beat ("beats"). When the nearest downbeat would
leave the shot shorter than one beat, the cut lands on the nearest beat that leaves at least one beat
instead. A shot marked keep-length keeps its seconds and the following cuts move instead. Past the
end of the measured grid, beats continue at the measured period.
"""
from __future__ import annotations

import bisect
import dataclasses
from collections.abc import Sequence

EPS = 1e-6


@dataclasses.dataclass(frozen=True)
class ShotLength:
    id: object
    seconds: float
    keep_length: bool = False


@dataclasses.dataclass(frozen=True)
class Change:
    id: object
    before: float
    after: float


@dataclasses.dataclass(frozen=True)
class Grid:
    beats: tuple[float, ...]      # film time, ascending
    downbeats: tuple[float, ...]  # film time, ascending
    period: float                 # one beat, seconds


def film_grid(beats: Sequence[float], downbeats: Sequence[float], offset: float, until: float) -> Grid:
    """The song's grid moved to film time and extended at the measured period up to `until` (film
    seconds), keeping the bar phase."""
    if len(beats) < 2:
        raise ValueError("the grid needs at least two beats")
    gaps = sorted(b - a for a, b in zip(beats, beats[1:]))
    period = gaps[len(gaps) // 2]
    down_set = {round(d, 4) for d in downbeats}
    per_bar = 4
    if len(downbeats) >= 2:
        bar_gaps = sorted(b - a for a, b in zip(downbeats, downbeats[1:]))
        per_bar = max(1, round(bar_gaps[len(bar_gaps) // 2] / period))
    song_beats = list(beats)
    flags = [round(b, 4) in down_set for b in song_beats]
    last_down = max((i for i, f in enumerate(flags) if f), default=None)
    t = song_beats[-1]
    while t - offset < until + 2 * period * per_bar:
        t += period
        song_beats.append(t)
        i = len(song_beats) - 1
        flags.append(last_down is not None and (i - last_down) % per_bar == 0)
    fb = tuple(b - offset for b in song_beats if b - offset > EPS)
    fd = tuple(b - offset for b, f in zip(song_beats, flags) if f and b - offset > EPS)
    return Grid(fb, fd, period)


def _nearest(points: Sequence[float], target: float, lo: float = float("-inf")) -> float | None:
    """The point nearest `target` among those >= lo (ties go to the earlier point)."""
    start = bisect.bisect_left(points, lo - EPS)
    pts = points[start:]
    if not pts:
        return None
    i = bisect.bisect_left(pts, target)
    best = [p for p in (pts[i - 1] if i > 0 else None, pts[i] if i < len(pts) else None) if p is not None]
    return min(best, key=lambda p: (abs(p - target), p))


def snap(shots: Sequence[ShotLength], beats: Sequence[float], downbeats: Sequence[float],
         offset: float = 0.0, to: str = "bars") -> list[Change]:
    """The shots whose seconds change, with old and new seconds."""
    if to not in ("bars", "beats"):
        raise ValueError("snap to bars or beats")
    total = sum(float(s.seconds) for s in shots)
    grid = film_grid(beats, downbeats, offset, total + 1)
    changes: list[Change] = []
    start = 0.0
    for shot in shots:
        seconds = float(shot.seconds)
        if shot.keep_length:
            start += seconds
            continue
        target = start + seconds
        min_end = start + grid.period
        cut = None
        if to == "bars":
            cut = _nearest(grid.downbeats, target)
            if cut is not None and cut < min_end - EPS:
                cut = None
        if cut is None:
            cut = _nearest(grid.beats, target, lo=min_end)
        new = round(cut - start, 3)
        if abs(new - seconds) > 1e-3:
            changes.append(Change(shot.id, seconds, new))
        start = cut
    return changes
