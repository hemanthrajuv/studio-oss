# SPDX-License-Identifier: AGPL-3.0-or-later
"""1.2: stage kinds, built-in templates and the checklist loader (no database needed)."""
import pathlib

import pytest

from studio.projects import catalog
from studio.projects.kinds import STAGE_KINDS


def test_stage_kinds_canonical_order():
    assert STAGE_KINDS == ("premise", "script", "breakdown", "preproduction", "music",
                           "references", "generation", "review", "edit", "delivery")


@pytest.mark.parametrize("key", ["short-film", "ad", "music-video", "episode"])
def test_each_builtin_template_loads(key):
    t = catalog.builtin_templates()[key]
    assert t["builtin"] and t["name"] and t["stages"]
    for s in t["stages"]:
        assert s["kind"] in STAGE_KINDS
        if s["gate"]:
            assert s["approver"]


def test_builtin_order():
    assert list(catalog.builtin_templates())[:4] == ["short-film", "ad", "music-video", "episode"]


def test_short_film_stages():
    names = [s["name"] for s in catalog.builtin_templates()["short-film"]["stages"]]
    assert names == ["Premise", "Script", "Breakdown", "Pre-production", "References", "Generation",
                     "Review", "Edit", "Delivery"]


def test_music_video_has_treatment_music_and_no_script():
    stages = catalog.builtin_templates()["music-video"]["stages"]
    assert stages[0] == {"kind": "premise", "name": "Treatment", "gate": "Gate A",
                         "approver": {"role": "director"}}
    assert any(s["kind"] == "music" and s["name"] == "Music" for s in stages)
    assert not any(s["kind"] == "script" for s in stages)


def test_episode_runtime_and_showrunner():
    t = catalog.builtin_templates()["episode"]
    assert t["settings"] == {"runtime_minutes": 22}
    script = next(s for s in t["stages"] if s["kind"] == "script")
    assert script["approver"] == {"role": "producer"}


def test_unknown_kind_fails_startup(tmp_path: pathlib.Path):
    (tmp_path / "bad.yaml").write_text(
        "key: bad\nname: Bad\nstages:\n  - {kind: colour-grade, name: Grade, gate: null, approver: null}\n")
    with pytest.raises(catalog.TemplateError, match="unknown stage kind 'colour-grade'"):
        catalog.load_templates(tmp_path)


def test_app_startup_validates_templates(monkeypatch, tmp_path):
    """create_app() refuses to start when a built-in template is bad."""
    from studio.main import create_app
    (tmp_path / "short-film.yaml").write_text(
        "key: short-film\nname: S\nstages:\n  - {kind: nope, name: X, gate: null, approver: null}\n")
    monkeypatch.setattr(catalog, "TEMPLATES_DIR", tmp_path)
    catalog.builtin_templates.cache_clear()
    try:
        with pytest.raises(catalog.TemplateError):
            create_app()
    finally:
        catalog.builtin_templates.cache_clear()


@pytest.mark.parametrize("stage,msg", [
    ({"kind": "premise", "name": "P", "gate": "Gate A", "approver": None}, "needs an approver"),
    ({"kind": "premise", "name": "P", "gate": "Gate A", "approver": {"role": "boss"}}, "unknown approver role"),
    ({"kind": "premise", "name": "", "gate": None, "approver": None}, "name must be"),
    ({"kind": "premise", "name": "P", "colour": 1}, "unknown field"),
])
def test_stage_validation(stage, msg):
    with pytest.raises(catalog.TemplateError, match=msg):
        catalog.validate_stage(stage)


def test_checklist_missing_file_is_empty(tmp_path):
    assert catalog.load_checklist("premise", tmp_path) == []


def test_checklist_list_and_mapping_forms(tmp_path):
    (tmp_path / "premise.yaml").write_text("- One\n- Two\n")
    (tmp_path / "script.yaml").write_text("checks:\n  - Three\n")
    assert catalog.load_checklist("premise", tmp_path) == ["One", "Two"]
    assert catalog.load_checklist("script", tmp_path) == ["Three"]


def test_checklist_bad_file_and_unknown_kind(tmp_path):
    (tmp_path / "premise.yaml").write_text("checks: 3\n")
    with pytest.raises(catalog.TemplateError):
        catalog.load_checklist("premise", tmp_path)
    with pytest.raises(catalog.TemplateError):
        catalog.load_checklist("colour-grade", tmp_path)
