# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.1: prompt assembly with tagged parts, and the house-lesson lint (warnings only)."""
import pathlib

from studio.generation import presets, prompt, prompt_lint

GOOD = pathlib.Path(__file__).parent / "fixtures" / "gen_packs"

NELL = ("Nell Achterberg, 34, wiry, weathered olive skin, short ash-blonde hair under a dented white hard hat,\n"
        "a thin scar through the left eyebrow; grey-green eyes.  ")  # trailing spaces and a newline on purpose


def chips():
    return {c.entry_id: c for c in presets.load(GOOD).chips}


def test_descriptor_byte_identical_and_parts_tagged():
    c = chips()
    a = prompt.assemble(
        shot_prompt="Nell climbs the last rung of the ladder into the lamp room.",
        characters=[prompt.Character("Nell", asset_id="a1", lock_id="l2", lock_version=2, descriptor=NELL)],
        chips=[c["light-rim"], c["size-close-up"], c["lens-35"]], shot_ref={"shot_id": "s12b"})
    assert NELL in a.prompt
    assert NELL.encode() in a.prompt.encode()
    kinds = [p.source_kind for p in a.parts]
    assert kinds == ["shot_plan", "lock", "chip", "chip", "chip"]
    lock = a.parts[1]
    assert lock.text == NELL and lock.source_ref == {"character": "Nell", "asset_id": "a1", "lock_id": "l2",
                                                     "version": 2}
    assert [p.source_ref["group"] for p in a.parts[2:]] == ["size", "lens", "light"]  # group order
    assert a.parts[2].source_ref["pack_version"] == "1.2.0"
    assert a.lock_versions == {"l2": {"character": "Nell", "asset_id": "a1", "version": 2}}
    assert a.typed == "Nell climbs the last rung of the ladder into the lamp room."
    assert a.prompt.startswith("Nell climbs the last rung")
    assert a.parts_json()[0] == {"text": a.typed, "source_kind": "shot_plan", "source_ref": {"shot_id": "s12b"}}


def test_typed_override_replaces_shot_prompt():
    a = prompt.assemble(shot_prompt="planned text", typed_override="Nell at the window, rain outside")
    assert [p.source_kind for p in a.parts] == ["typed"]
    assert a.prompt == "Nell at the window, rain outside."
    assert prompt.assemble(shot_prompt="planned text", typed_override="   ").parts[0].source_kind == "shot_plan"


def test_one_chip_per_group_in_prompt():
    c = chips()
    a = prompt.assemble(shot_prompt="x", chips=[c["size-medium"], c["size-close-up"]])
    assert c["size-close-up"].phrase in a.prompt and c["size-medium"].phrase not in a.prompt


def test_wardrobe_rule_replaces_outfit_text():
    outfit = "a mustard-yellow oilskin coat over a navy jumper"
    shot = f"Nell, in {outfit}, checks the lamp. Rain streaks the glass."
    without_ref = prompt.assemble(shot_prompt="Nell checks the lamp.", characters=[
        prompt.Character("Nell", descriptor="Nell, 34.", outfit=outfit)])
    assert outfit in without_ref.prompt and prompt.WARDROBE_RULE not in without_ref.prompt
    assert [p.source_kind for p in without_ref.parts] == ["shot_plan", "lock", "card"]

    a = prompt.assemble(shot_prompt=shot, characters=[
        prompt.Character("Nell", descriptor="Nell, 34.", outfit=outfit, wardrobe_reference=True)])
    assert outfit not in a.prompt
    assert prompt.WARDROBE_RULE in a.prompt
    rule = next(p for p in a.parts if p.source_kind == "house_rule")
    assert rule.source_ref == {"rule": "wardrobe", "character": "Nell"}
    assert a.parts[0].text == "Nell checks the lamp. Rain streaks the glass." and a.parts[0].source_ref["outfit_removed"] == [outfit]
    assert a.typed == shot  # the prompt as typed is kept whole


def test_character_without_held_lock_adds_no_descriptor():
    a = prompt.assemble(shot_prompt="Two keepers talk.", characters=[prompt.Character("Bram")])
    assert [p.source_kind for p in a.parts] == ["shot_plan"] and a.lock_versions == {}


def codes(text):
    return [w.code for w in prompt_lint.lint_text(text)]


def test_lint_negation_hard_hat_off():
    ws = prompt_lint.lint_text("Nell, hard hat off, wipes her brow.")
    assert [w.code for w in ws] == ["negation"]
    assert ws[0].text == "off" and "what should be seen" in ws[0].message
    for t in ("no rain", "without a hat", "she doesn't smile", "never blinks"):
        assert "negation" in codes(t), t
    assert codes("Nell bareheaded, gaze off-frame left") == []


def test_lint_camera_brand():
    assert "brand" in codes("shot on an ARRI Alexa with Cooke lenses")
    ws = [w for w in prompt_lint.lint_text("Canon 50mm look") if w.code == "brand"]
    assert ws and ws[0].text == "Canon"
    assert "brand" not in codes("a red coat and a sony-free scene".replace("sony", "radio"))


def test_lint_gaze_at_camera():
    for t in ("she looks at the camera", "staring into the lens", "eye contact with the viewer",
              "speaks to camera", "he points at the camera"):
        assert "gaze" in codes(t), t
    assert "gaze" not in codes("she looks at Bram across the table")


def test_lint_by_part_names_its_source():
    a = prompt.assemble(shot_prompt="Nell looks at the camera.",
                        characters=[prompt.Character("Nell", descriptor="no hat", lock_id="l1", lock_version=1)])
    by_code = {w.code: w for w in a.warnings}
    assert by_code["gaze"].part == 0 and by_code["gaze"].source_kind == "shot_plan"
    assert by_code["negation"].part == 1 and by_code["negation"].source_kind == "lock"
    assert a.warnings_json()[0]["code"]
