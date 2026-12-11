# SPDX-License-Identifier: AGPL-3.0-or-later
"""Flip continuity rules (takes-and-edits 4.3): each block names its rule; a neutral shot passes."""
from studio.takes.continuity import LockFacts, ShotFacts, flip_blocks, neighbours_in_scene


def rules(blocks):
    return [b.rule for b in blocks]


def test_neutral_shot_passes():
    shot = ShotFacts("12B", has_text=False, screen_direction="neutral")
    near = [ShotFacts("12A", screen_direction="ltr"), ShotFacts("12C", screen_direction="ltr")]
    assert flip_blocks(shot, [LockFacts("Mara", [])], near) == []


def test_text_blocks():
    b = flip_blocks(ShotFacts("12B", has_text=True))
    assert rules(b) == ["text"] and b[0].reason == "text would read backwards"


def test_one_sided_lock_feature_blocks():
    b = flip_blocks(ShotFacts("12B"), [LockFacts("Mara", ["scar on left cheek"], "lock-1", 3),
                                        LockFacts("Ivo", [])])
    assert rules(b) == ["one_sided"]
    assert b[0].reason == "Mara's scar on left cheek would switch sides"
    assert b[0].detail["lock_version"] == 3


def test_screen_direction_with_both_neighbours():
    shot = ShotFacts("12B", screen_direction="ltr")
    near = [ShotFacts("12A", screen_direction="ltr"), ShotFacts("12C", screen_direction="ltr")]
    b = flip_blocks(shot, [], near)
    assert rules(b) == ["screen_direction"]
    assert b[0].reason == "breaks screen direction with 12A and 12C"
    assert b[0].detail == {"direction": "ltr", "neighbours": ["12A", "12C"]}


def test_screen_direction_names_only_matching_neighbours():
    shot = ShotFacts("12B", screen_direction="rtl")
    near = [ShotFacts("12A", screen_direction="ltr"), ShotFacts("12C", screen_direction="rtl")]
    assert flip_blocks(shot, [], near)[0].reason == "breaks screen direction with 12C"


def test_directional_shot_with_differing_neighbours_passes():
    shot = ShotFacts("12B", screen_direction="ltr")
    near = [ShotFacts("12A", screen_direction="rtl"), ShotFacts("12C", screen_direction="neutral")]
    assert flip_blocks(shot, [], near) == []


def test_every_rule_is_reported():
    shot = ShotFacts("12B", has_text=True, screen_direction="ltr")
    b = flip_blocks(shot, [LockFacts("Mara", ["parting on the right", "watch on left wrist"])],
                    [ShotFacts("12A", screen_direction="ltr")])
    assert rules(b) == ["text", "one_sided", "screen_direction"]
    assert b[1].reason == "Mara's parting on the right and watch on left wrist would switch sides"


class S:
    def __init__(self, id, scene):
        self.id, self.scene_element_id = id, scene


def test_neighbours_stay_within_the_scene():
    ordered = [S(1, "s1"), S(2, "s2"), S(3, "s2"), S(4, "s2"), S(5, "s3")]
    assert [s.id for s in neighbours_in_scene(ordered, 3)] == [2, 4]
    assert [s.id for s in neighbours_in_scene(ordered, 2)] == [3]
    assert [s.id for s in neighbours_in_scene(ordered, 1)] == []
    assert neighbours_in_scene(ordered, 99) == []
