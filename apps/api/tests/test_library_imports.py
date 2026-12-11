# SPDX-License-Identifier: AGPL-3.0-or-later
"""import-packs and import-defaults (learning-loop 4.7)."""
import pytest

from studio import library
from studio.library import schema, tool
from studio.library.check import check
from studio.library.imports import import_defaults, import_packs
from studio.prompts import registry
from test_library_check import write_prompt_pack


@pytest.fixture
def dirs(tmp_path):
    d, packs = tmp_path / "library", tmp_path / "packs"
    tool.save(schema.empty(), d)
    packs.mkdir()
    return d, packs


def versions(d, key):
    library.clear_cache()
    return [(v.number, v.status, v.source, v.text.strip()) for v in library.load(tool.sqlite_path(d)).versions(key)]


def test_edited_pack_prompt_adds_v2_and_leaves_v1(dirs):
    d, packs = dirs
    write_prompt_pack(packs, "First text about {{subject}}.")
    assert import_packs(packs, d) == ["prompt cards.shot v1 (live) from demo@1.0.0:still"]
    write_prompt_pack(packs, "Edited text about {{subject}}.")
    assert import_packs(packs, d) == ["prompt cards.shot v2 (candidate) from demo@1.0.0:still"]
    assert versions(d, "cards.shot") == [(1, "live", "pack", "First text about {{subject}}."),
                                         (2, "candidate", "pack", "Edited text about {{subject}}.")]
    v2 = library.load(tool.sqlite_path(d)).versions("cards.shot")[1]
    assert v2.source_ref == "demo@1.0.0:still"


def test_rerun_adds_nothing_and_leaves_both_files(dirs):
    d, packs = dirs
    write_prompt_pack(packs, "First text about {{subject}}.")
    import_packs(packs, d)
    before = (tool.sqlite_path(d).read_bytes(), tool.sql_path(d).read_text())
    assert import_packs(packs, d) == []
    assert (tool.sqlite_path(d).read_bytes(), tool.sql_path(d).read_text()) == before
    assert check(d, packs_root=packs, registered=False) == []


def test_import_defaults_adds_v1_for_new_keys_only(dirs):
    d, packs = dirs
    defaults = {"cards.new": registry.Default("cards.new", "Card for {{subject}} at {{place}}.", "Card", None,
                                              ("flux",), "studio.demo")}
    assert import_defaults(d, defaults) == ["prompt cards.new v1 (live) from studio.demo"]
    assert import_defaults(d, defaults) == []
    lib = library.load(tool.sqlite_path(d))
    v = lib.live_prompt_version("cards.new")
    assert v.variables == ("place", "subject") and v.source_ref == "code:studio.demo"


def test_repo_library_is_seeded_from_the_starter_packs():
    library.clear_cache()
    lib = library.current()
    assert {"keyframe-basics", "take-basics", "story-rubric"} <= set(lib.rubrics)
    assert {"keyframe.still", "take.image-to-video"} <= set(lib.prompts)
    assert "morph" in [c["key"] for c in lib.live_rubric_version("take-basics").criteria]
    assert check() == []
