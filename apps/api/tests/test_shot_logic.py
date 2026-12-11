# SPDX-License-Identifier: AGPL-3.0-or-later
"""5.2 and 5.3 pure logic: the one-action heuristic and split, and the complexity score (no database)."""
import pytest

from studio.preproduction import actions, complexity
from studio.preproduction.complexity import ShotFacts


# ---------------------------------------------------------------- one action

def test_spec_two_action_example():
    text = "Nell lifts the lamp and then turns to the tunnel"
    assert actions.actions(text) == ["Nell lifts the lamp", "Nell turns to the tunnel"]
    assert actions.has_several(text)
    assert "2 actions" in actions.warning(text)


@pytest.mark.parametrize("text", [
    "Nell lifts the lamp",
    "Nell and Tom walk into the cage",          # a plain "and" between subjects is one action
    "Mr. Hale nods slowly",                     # an abbreviation is not a sentence end
    "Old Tom coughs into his sleeve",
    "",
])
def test_single_action_gets_no_warning(text):
    assert actions.warning(text) is None
    assert not actions.has_several(text)


@pytest.mark.parametrize("text, expected", [
    ("She waits. Then the lamp dies.", ["She waits", "The lamp dies"]),
    ("Old Tom coughs; he spits into the dust", ["Old Tom coughs", "He spits into the dust"]),
    ("Nell lifts the lamp while the cage drops", ["Nell lifts the lamp", "The cage drops"]),
    ("She lifts the lamp then turns", ["She lifts the lamp", "She turns"]),
])
def test_other_joiners(text, expected):
    assert actions.actions(text) == expected


def test_divide_seconds_adds_back_up():
    assert actions.divide_seconds(5, 2) == [2.5, 2.5]
    assert actions.divide_seconds(3.3, 2) == [1.7, 1.6]
    assert sum(actions.divide_seconds(7, 3)) == pytest.approx(7)
    with pytest.raises(ValueError):
        actions.divide_seconds(0.1, 2)


# ---------------------------------------------------------------- complexity

HARD = ShotFacts(size="medium two-shot", move="dolly in", seconds=8, action="Nell argues with Tom",
                 people=2, tracked_faces=2, dialogue=True)


def test_spec_hard_shot():
    c = complexity.score(HARD)
    assert c.band == "hard"
    assert {"tracked_faces", "move", "dialogue", "long"} <= set(c.factors)
    assert c.score == pytest.approx(sum(c.factors.values()))


def test_static_move_lowers_the_score():
    before = complexity.score(HARD)
    after = complexity.score(ShotFacts(**{**HARD.__dict__, "move": "static"}))
    assert after.score < before.score
    assert "move" not in after.factors and "move" in before.factors


def test_simple_shot_and_bands():
    c = complexity.score(ShotFacts(size="insert", move="static", seconds=3, action="The lamp flickers"))
    assert c.band == "simple" and c.score < 0.35
    assert complexity.band(0.34) == "simple"
    assert complexity.band(0.35) == "medium"
    assert complexity.band(0.65) == "hard"


def test_score_is_clipped_to_one():
    c = complexity.score(ShotFacts(size="extreme wide", move="crane up", seconds=12,
                                   action="Nell runs through the rain holding the lamp, shouting",
                                   people=3, tracked_faces=2, dialogue=True))
    assert c.score == 1.0
    assert {"wide_faces", "weather_fx", "hands_props", "subject_motion"} <= set(c.factors)


def test_one_person_counts_half():
    one = complexity.score(ShotFacts(people=1, tracked_faces=1, move="static"))
    assert one.factors == {"faces": complexity.WEIGHTS["faces"] / 2,
                           "tracked_faces": complexity.WEIGHTS["tracked_faces"] / 2}


def test_people_named():
    assert complexity.people_named("Nell turns to Tom", ["NELL", "OLD TOM", "MOM"]) == ["NELL", "OLD TOM"]
