# SPDX-License-Identifier: AGPL-3.0-or-later
"""Structure of the two starter packs, the Gate A/B checklists, and the start-up check."""
import shutil

import pytest
import yaml

from studio.config import REPO_ROOT
from studio.writing import packs

PACKS = REPO_ROOT / "packs"
CHECKLISTS = REPO_ROOT / "apps/api/studio/projects/checklists"


def test_story_rubric_structure():
    meta = yaml.safe_load((PACKS / "story-rubric/pack.yaml").read_text())
    assert meta["licence"] == "CC-BY-4.0" and meta["sources"]
    r = packs.load_rubric(PACKS)
    assert r.ref == "story-rubric@1" and r.pass_mark == 0.70
    ids = [c.id for c in r.criteria]
    assert ids == ["hook", "coherence", "payoff", "want_vs_need", "specificity",
                   "turns_not_polish", "one_pass_clarity"]
    raw = yaml.safe_load((PACKS / "story-rubric/rubric.yaml").read_text())
    assert all(c.get("source") for c in raw["criteria"]), "every criterion cites its source"
    assert all(c.weight > 0 for c in r.criteria)
    assert "pass mark 0.70" in r.text() and "[hook, weight 1.5]" in r.text()


def test_story_craft_structure():
    meta = yaml.safe_load((PACKS / "story-craft/pack.yaml").read_text())
    assert meta["licence"] == "CC-BY-4.0" and meta["sources"]
    assert set(meta["files"]) == {"premise.md", "script.md", "critique.md"}
    craft = packs.load_craft(PACKS)
    for stage in ("premise", "script", "critique"):
        (name, text), = craft[stage]
        assert name == f"story-craft@1 — {stage}" and text.startswith("# ") and "---" not in text[:5]


def test_gate_checklists_ported_from_prototype():
    premise = yaml.safe_load((CHECKLISTS / "premise.yaml").read_text())["checks"]
    script = yaml.safe_load((CHECKLISTS / "script.yaml").read_text())["checks"]
    assert premise == ["One-Sentence Ache written",
                       "Send Test passes with a specific person type",
                       "Most people who aren't doing well would recognise themselves",
                       "Irony engine named: what we know that the characters don't",
                       "The clip identified: one scene that stands alone at 60–90s"]
    assert script == ["Every harness invariant present, checked one by one",
                      "Plant/payoff ledger written and balanced",
                      "Timeline ledger written (ages/dates at every act break)",
                      "Conveniences turned into shown choices, or cut",
                      "Fresh-Mind Audit passed: one-pass parse, attribution check, callback ledger"]


def test_startup_check_passes_on_the_repo():
    packs.check(PACKS)


@pytest.mark.parametrize("missing", ["story-rubric/rubric.yaml", "story-craft/script.md",
                                     "story-craft/pack.yaml"])
def test_missing_pack_file_fails_clearly(tmp_path, missing):
    shutil.copytree(PACKS, tmp_path / "packs")
    (tmp_path / "packs" / missing).unlink()
    with pytest.raises(packs.PackError, match="pack file missing: .*" + missing.replace("/", ".")):
        packs.check(tmp_path / "packs")


def test_bad_rubric_fails(tmp_path):
    shutil.copytree(PACKS, tmp_path / "packs")
    (tmp_path / "packs/story-rubric/rubric.yaml").write_text("pass_mark: 2\ncriteria: []\n")
    with pytest.raises(packs.PackError):
        packs.check(tmp_path / "packs")


def test_startup_fails_when_packs_missing(tmp_path, monkeypatch):
    """create_app() refuses to start without the packs (the error names the missing file)."""
    from studio.main import create_app  # imported first: importing builds the app with the real packs
    monkeypatch.setenv("STUDIO_PACKS_ROOT", str(tmp_path / "nowhere"))
    with pytest.raises(packs.PackError, match="pack file missing"):
        create_app()
