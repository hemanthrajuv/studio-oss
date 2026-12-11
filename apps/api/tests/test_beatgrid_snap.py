# SPDX-License-Identifier: AGPL-3.0-or-later
"""6.2 (pure part): snapping shot lengths to beats and bars."""
from studio.preproduction.beatgrid.snap import ShotLength, film_grid, snap

# 120 BPM 4/4 from 0.0 s: a beat every 0.5 s, a downbeat every 2.0 s, measured for 20 s
BEATS = [i * 0.5 for i in range(40)]
DOWNS = BEATS[::4]


def cuts(shots, changes):
    new = {c.id: c.after for c in changes}
    t, out = 0.0, []
    for s in shots:
        t += new.get(s.id, s.seconds)
        out.append(round(t, 3))
    return out


def test_cuts_land_on_downbeats():
    shots = [ShotLength("a", 2.3), ShotLength("b", 3.1), ShotLength("c", 4.4)]
    changes = snap(shots, BEATS, DOWNS, to="bars")
    assert cuts(shots, changes) == [2.0, 6.0, 10.0]
    assert {(c.id, c.before, c.after) for c in changes} == {("a", 2.3, 2.0), ("b", 3.1, 4.0), ("c", 4.4, 4.0)}


def test_snap_to_beats():
    shots = [ShotLength("a", 2.3), ShotLength("b", 1.1)]
    assert cuts(shots, snap(shots, BEATS, DOWNS, to="beats")) == [2.5, 3.5]


def test_never_shorter_than_one_beat():
    # a 0.3 s shot: the nearest downbeat (2.0, the shot's own start) would leave nothing
    shots = [ShotLength("a", 2.0), ShotLength("b", 0.3), ShotLength("c", 1.6)]
    changes = snap(shots, BEATS, DOWNS, to="bars")
    assert cuts(shots, changes) == [2.0, 2.5, 4.0]
    assert all(c.after >= 0.5 for c in changes)


def test_keep_length_shot_unchanged_and_following_cuts_move():
    shots = [ShotLength("a", 1.9), ShotLength("b", 1.3, keep_length=True), ShotLength("c", 2.5)]
    changes = snap(shots, BEATS, DOWNS, to="bars")
    assert "b" not in {c.id for c in changes}
    assert cuts(shots, changes) == [2.0, 3.3, 6.0]


def test_offset_moves_the_grid():
    # film starts 2.25 s into the song: downbeats at film 1.75, 3.75, ...
    shots = [ShotLength("a", 2.0)]
    assert cuts(shots, snap(shots, BEATS, DOWNS, offset=2.25, to="bars")) == [1.75]


def test_grid_extends_past_the_measured_song():
    g = film_grid(BEATS[:8], DOWNS[:2], 0.0, until=10.0)
    assert 8.0 in [round(d, 3) for d in g.downbeats] and 9.5 in [round(b, 3) for b in g.beats]
    shots = [ShotLength("a", 9.2)]
    assert cuts(shots, snap(shots, BEATS[:8], DOWNS[:2], to="bars")) == [10.0]
