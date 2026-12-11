# SPDX-License-Identifier: AGPL-3.0-or-later
"""Salvage ladder order (takes-and-edits 4.1): built-in order, a pack reordering it, and the
`salvage_ladder` pack kind. No database."""
import pathlib
import textwrap

from studio.packs import validate_pack
from studio.takes import ladder

FIX = pathlib.Path(__file__).parent / "fixtures" / "salvage_packs"


def write(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text).lstrip())
    return root


MANIFEST = """
    name: lad
    version: 1.0.0
    licence: CC-BY-4.0
    description: A fixture pack.
"""


def test_default_order_with_free_marked(tmp_path):
    lad = ladder.ladder(root=tmp_path)    # no packs installed
    assert lad.order == ["retrim", "punch_in", "flip", "insert", "reseed", "reroll"]
    assert [r.free for r in lad.rungs] == [True, True, True, False, False, False]
    assert all(r.cost["label"] == "Free" for r in lad.rungs[:3])
    assert lad.source.kind == "builtin" and lad.source.label == "Built-in order"


def test_default_when_the_packs_root_is_missing(tmp_path):
    assert ladder.ladder(root=tmp_path / "nope").source.kind == "builtin"


def test_pack_reorders_and_is_named_as_the_source():
    lad = ladder.ladder(root=FIX)
    assert lad.order == ["punch_in", "retrim", "flip", "insert", "reseed", "reroll"]
    assert lad.source.kind == "pack"
    assert lad.source.label == "Punch-in first (salvage-reorder 0.1.0)"
    assert lad.rungs[0].why.startswith("Framing faults")
    assert lad.rungs[2].why == ladder.BUILTIN_WHY["flip"]   # left out by the pack: built-in text
    d = lad.as_dict()
    assert d["source"]["pack"] == "salvage-reorder" and d["source"]["entry_id"] == "punch-first"


def test_costs_and_blocks_attach_to_rungs(tmp_path):
    lad = ladder.ladder(root=tmp_path, costs={"reroll": "1.20"},
                        blocks={"flip": [{"rule": "text", "reason": "text would read backwards"}]})
    by = {r.op: r for r in lad.rungs}
    assert by["reroll"].cost == {"kind": "quote", "usd": "1.20", "label": "About $1.20, quoted before it runs"}
    assert by["reseed"].cost["usd"] is None
    assert by["insert"].cost["kind"] == "new_shot"
    assert by["flip"].blocked == [{"rule": "text", "reason": "text would read backwards"}]


def test_invalid_ladder_is_skipped_with_a_warning(tmp_path):
    write(tmp_path / "lad", {"pack.yaml": MANIFEST, "entries/l.yaml": """
        id: bad
        kind: salvage_ladder
        title: Bad ladder
        sources: [Somebody]
        steps:
          - op: retrim
            why: a
          - op: retrim
            why: b
    """})
    lad = ladder.ladder(root=tmp_path)
    assert lad.source.kind == "builtin"
    assert any("steps repeat: retrim" in w for w in lad.warnings)


def test_second_ladder_is_reported_not_merged(tmp_path):
    for name, first in (("a-lad", "flip"), ("b-lad", "reroll")):
        write(tmp_path / name, {"pack.yaml": MANIFEST.replace("name: lad", f"name: {name}"),
                                "entries/l.yaml": f"""
            id: l
            kind: salvage_ladder
            title: {name}
            sources: [Somebody]
            steps:
              - op: {first}
                why: first
        """})
    lad = ladder.ladder(root=tmp_path)
    assert lad.order[0] == "flip"
    assert any("b-lad/l: another salvage ladder" in w for w in lad.warnings)


def test_pack_kind_validates_ops(tmp_path):
    write(tmp_path / "lad", {"pack.yaml": MANIFEST, "entries/l.yaml": """
        id: l
        kind: salvage_ladder
        title: Unknown op
        sources: [Somebody]
        steps:
          - op: upscale
            why: not a salvage op
    """})
    report = validate_pack(tmp_path / "lad")
    assert not report.ok
    assert any("steps" in str(i) for i in report.issues)
