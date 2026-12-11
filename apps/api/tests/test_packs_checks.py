# SPDX-License-Identifier: AGPL-3.0-or-later
"""Declarative pack tests, the CLI, the index rows and the source audit (learning-loop 2.2)."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

from studio.config import REPO_ROOT
from studio.packs import checks, index, validate_all
from studio.packs.__main__ import main
from studio.packs.audit import audit
from test_packs_format import MANIFEST, PRESET, PROMPT_MD, RUBRIC, write

API_DIR = REPO_ROOT / "apps/api"


@pytest.fixture
def pack(tmp_path):
    return write(tmp_path / "packs" / "demo", {
        "pack.yaml": MANIFEST, "entries/cu.yaml": PRESET, "entries/rubric.yaml": RUBRIC,
        "entries/keyframe.md": PROMPT_MD,
        "tests/basics.yaml": """
            tests:
              - rule: rubric_weights_sum_to_one
              - rule: rubric_criteria
                entries: [keyframe-basics]
                keys: [gaze, identity]
              - rule: prompt_renders
                expect: ["exactly as in the reference picture", "a mine tunnel"]
                forbid: ["{{"]
              - rule: no_brand_names
              - rule: max_words
                field: phrase
                max: 12
              - rule: linked_source
                entries: [cu]
        """})


def failures(run):
    return [str(r) for r in run.results if not r.ok]


def test_fixture_pack_passes(pack):
    (run,) = checks.run(pack.parent)
    assert run.ok, failures(run)
    assert {r.rule for r in run.results} >= {"rubric_weights_sum_to_one", "prompt_renders", "no_brand_names"}


def test_weights_summing_to_point_nine_fail_naming_rubric_and_rule(pack):
    (pack / "entries/rubric.yaml").write_text(textwrap.dedent(RUBRIC).replace("weight: 0.4", "weight: 0.3"))
    (run,) = checks.run(pack.parent)
    assert not run.ok
    assert failures(run) == [
        "FAIL demo: keyframe-basics: rule rubric_weights_sum_to_one: weights sum to 0.9, expected 1"]


def test_cli_fails_with_the_rubric_and_rule_named(pack, capsys):
    (pack / "entries/rubric.yaml").write_text(textwrap.dedent(RUBRIC).replace("weight: 0.4", "weight: 0.3"))
    assert main(["test", str(pack.parent)]) == 1
    out = capsys.readouterr().out
    assert "keyframe-basics: rule rubric_weights_sum_to_one: weights sum to 0.9, expected 1" in out
    assert "0 of 1 pack(s) passed, 1 failed" in out
    assert main(["test", str(pack)]) == 1  # a single pack folder works as the path too


@pytest.mark.parametrize("edit, expected", [
    (("entries/cu.yaml", "close-up, the face", "close-up on an ARRI Alexa, the face"),
     "FAIL demo: cu: rule no_brand_names: phrase names alexa, arri"),
    (("entries/keyframe.md", "a mine tunnel}", "a mine tunnel, extra: x}"), None),
    (("entries/keyframe.md", "outfit exactly as in the reference picture", "outfit as written"),
     "FAIL demo: keyframe-generic: rule prompt_renders: sample 1: expected 'exactly as in the reference picture'"),
    (("tests/basics.yaml", "rule: max_words", "rule: max_wordz"), "unknown rule (known: "),
    (("tests/basics.yaml", "entries: [cu]", "entries: [nope]"), "FAIL demo: nope: rule linked_source: no such entry"),
    (("tests/basics.yaml", "keys: [gaze, identity]", "keys: [gaze, identity, outfit]"),
     "rule rubric_criteria: missing outfit"),
])
def test_rules_fail_clearly(pack, edit, expected):
    rel, old, new = edit
    path = pack / rel
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    (run,) = checks.run(pack.parent)
    if expected is None:  # an extra sample value is harmless
        assert run.ok, failures(run)
    else:
        assert any(expected in f for f in failures(run)), failures(run)


def test_invalid_pack_reports_format_and_skips_tests(pack):
    (pack / "entries/cu.yaml").write_text(PRESET.split("    sources:")[0])
    (run,) = checks.run(pack.parent)
    assert failures(run) == ["FAIL demo: cu: rule format: entries/cu.yaml: sources: every entry needs at least one source"]


def test_pack_tests_use_the_fake_adapter_only(pack, monkeypatch):
    """Even with a real model source configured, the gateway inside a pack test run is the fake one."""
    from studio.llm import gateway
    from studio.llm.fake import FAKE
    seen = []

    @checks.rule("calls_model", kind="prompt")
    def calls_model(report, test, entries):
        seen.append(gateway.get_adapter())
        return [(e.id, True, "") for e in entries]

    monkeypatch.setenv("STUDIO_ENV", "dev")
    monkeypatch.setenv("STUDIO_LLM_ADAPTER", "claude_cli")
    (pack / "tests/model.yaml").write_text("tests:\n  - rule: calls_model\n")
    try:
        (run,) = checks.run(pack.parent)
    finally:
        checks.RULES.pop("calls_model")
    assert run.ok, failures(run)
    assert seen == [FAKE]
    assert os.environ["STUDIO_ENV"] == "dev" and os.environ["STUDIO_LLM_ADAPTER"] == "claude_cli"


def test_index_rows_only_from_valid_packs(pack):
    write(pack.parent / "broken", {"pack.yaml": MANIFEST.replace("demo", "broken"),
                                   "entries/x.yaml": PRESET.split("    sources:")[0]})
    idx = index.build(pack.parent)
    status = {p["name"]: (p["status"], p["entries"]) for p in idx.packs}
    assert status == {"broken": ("invalid", 0), "demo": ("ok", 3)}
    assert "sources: every entry needs at least one source" in idx.packs[0]["error"]
    cu = next(e for e in idx.entries if e["entry_id"] == "cu")
    assert cu["pack"] == "demo" and cu["pack_version"] == "1.0.0" and cu["licence"] == "CC-BY-4.0"
    assert cu["body"]["phrase"].startswith("close-up") and cu["sources"][0]["url"].startswith("https://")
    assert "the face fills the frame" in cu["search_text"] and len(cu["file_sha256"]) == 64
    assert {e["pack"] for e in idx.entries} == {"demo"}


def test_index_cli_writes_json(pack, tmp_path):
    out = tmp_path / "index.json"
    assert main(["index", str(pack.parent), "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert len(data["entries"]) == 3 and data["packs"][0]["status"] == "ok"


def test_audit_finds_entries_without_sources_and_wrong_licence(pack):
    assert audit(pack.parent, require_urls=False) == ([], 3)
    problems, _ = audit(pack.parent, require_urls=True)
    assert problems == ["demo/entries/rubric.yaml: entry 'keyframe-basics': no source with a link"]
    (pack / "entries/cu.yaml").write_text(PRESET.split("    sources:")[0])
    (pack / "pack.yaml").write_text(textwrap.dedent(MANIFEST).replace("CC-BY-4.0", "MIT"))
    problems, _ = audit(pack.parent)
    assert problems == ["demo: licence is 'MIT', expected 'CC-BY-4.0'",
                        "demo/entries/cu.yaml: entry 'cu': no source"]


def test_repo_packs_pass_as_documented():
    """The command in packs/README.md, run over the repo's packs/ (this is the CI step: `make test`)."""
    env = {k: v for k, v in os.environ.items() if k not in ("STUDIO_ENV", "STUDIO_LLM_ADAPTER")}
    proc = subprocess.run([sys.executable, "-m", "studio.packs", "test", "../../packs"], cwd=API_DIR,
                          env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "pack(s) passed" in proc.stdout and "failed" not in proc.stdout.splitlines()[-1]
    problems, checked = audit(REPO_ROOT / "packs")
    assert problems == [] and checked > 0


STARTER = ["camera-presets", "lighting-presets", "composition-rubric", "model-templates", "scenarios"]


def test_starter_packs_cite_a_linked_source_for_every_entry():
    problems, checked = audit(REPO_ROOT / "packs", require_urls=True, only=set(STARTER))
    assert problems == [] and checked >= 60
    reports = {r.name: r for r in validate_all(REPO_ROOT / "packs")}
    assert all(reports[n].ok for n in STARTER)
    kinds = {le.entry.kind for n in STARTER for le in reports[n].entries}
    assert kinds == {"preset", "rubric", "prompt", "scenario", "benchmark", "note"}
    rubrics = {e.id: [c.key for c in e.criteria] for e in reports["composition-rubric"].of_kind("rubric")}
    assert set(rubrics) == {"keyframe-basics", "take-basics", "object-scene-basics"}
    groups = {e.group for n in ("camera-presets", "lighting-presets") for e in reports[n].of_kind("preset")}
    assert groups == {"size", "angle", "lens", "move", "light"}
    lens35 = reports["camera-presets"].entry("lens-35")
    assert 35 in lens35.match["lens_mm"]  # a shot planned at 35 mm preselects this chip


def test_documented_commands_run_as_written():
    """The commands in packs/README.md, verbatim, from apps/api."""
    readme = (REPO_ROOT / "packs/README.md").read_text()
    block = readme.split("Run from `apps/api`:")[1].split("```")[1]
    cmds = [line.split("#")[0].strip() for line in block.strip().splitlines() if line.strip()]
    assert len(cmds) == 4
    env = {k: v for k, v in os.environ.items() if k not in ("STUDIO_ENV", "STUDIO_LLM_ADAPTER")}
    for cmd in cmds:
        proc = subprocess.run(cmd.split(), cwd=API_DIR, env=env, capture_output=True, text=True, timeout=300)
        assert proc.returncode == 0, (cmd, proc.stdout[-2000:], proc.stderr[-2000:])
