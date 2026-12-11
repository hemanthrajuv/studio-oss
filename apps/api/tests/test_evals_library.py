# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 1.2: the library file's `eval_baselines` and `judges` tables (schema 2): build, dump and check
know them, an older (schema 1) text twin still parses, and `library check` passes on the repository."""
import uuid

import pytest

from libraryhelpers import make_library, sample_rows
from studio import library
from studio.library import check, sqltext, tool
from studio.library.__main__ import main as cli
from studio.library.schema import jtext


def rows_with_baseline():
    rows = sample_rows()
    pv = next(v for v in rows["prompt_versions"] if v["prompt_key"] == "cards.shot" and v["number"] == 2)
    rv = rows["rubric_versions"][0]
    rows["judges"] = [{"key": "keyframe-basics-v1", "judge_model": "claude-sonnet-5-5", "judge_prompt_version": "1",
                       "rubric_version_id": rv["id"], "created_at": "2026-12-11T00:00:00Z",
                       "calibration": jtext({"n": 40, "kappa": 0.71, "false_pass": 0.06, "agreement": 0.9,
                                             "date": "2026-12-11"})}]
    rows["eval_baselines"] = [{"id": str(uuid.uuid4()), "set_key": "gaze-set", "prompt_version_id": pv["id"],
                               "rubric_version_id": rv["id"], "judge_key": "keyframe-basics-v1", "mean": 0.81,
                               "passed": 1, "cases": 1, "tolerance": 0.02, "recorded_at": "2026-12-11T00:00:00Z",
                               "recorded_by": "record", "per_case": jtext({"1": {"score": 0.81, "passed": True}})}]
    return rows


def test_dump_build_dump_is_identical_with_baselines_and_judges(tmp_path):
    make_library(tmp_path, rows_with_baseline())
    first = tool.sql_path(tmp_path).read_text()
    assert "INSERT INTO eval_baselines(" in first and "INSERT INTO judges(" in first
    tool.sqlite_path(tmp_path).unlink()
    assert cli(["--dir", str(tmp_path), "build"]) == 0
    assert cli(["--dir", str(tmp_path), "dump"]) == 0
    assert tool.sql_path(tmp_path).read_text() == first
    lib = library.load(tool.sqlite_path(tmp_path))
    pv = lib.live_prompt_version("cards.shot")
    b = lib.baseline("gaze-set", pv.id)
    assert b is not None and b.mean == 0.81 and b.per_case["1"]["passed"] is True
    j = lib.judges["keyframe-basics-v1"]
    assert j.calibration["kappa"] == 0.71
    assert lib.judge_for("claude-sonnet-5-5", "1", j.rubric_version_id) == j


def test_check_names_a_baseline_without_its_judge(tmp_path):
    rows = rows_with_baseline()
    rows["judges"] = []
    make_library(tmp_path, rows)
    problems = check.check(tmp_path, registered=False, packs_root=tmp_path)
    assert any("eval_baselines gaze-set" in p and "no judges row" in p for p in problems), problems


def test_a_schema_1_text_twin_still_parses():
    text = sqltext.render(sample_rows())
    old = text.replace("PRAGMA user_version=2;", "PRAGMA user_version=1;")
    for name in ("eval_baselines", "judges"):
        start = old.index(f"CREATE TABLE {name} (")
        old = old[:start] + old[old.index(");\n", start) + 3:]
    rows = sqltext.parse(old)
    assert rows["eval_baselines"] == [] and rows["prompts"]
    with pytest.raises(sqltext.SqlTextError, match="has no table"):
        sqltext.parse(text.replace("PRAGMA user_version=2;", "PRAGMA user_version=1;"))


def test_library_check_passes_on_the_repository(database):
    """`database`: the check imports the app (prompt discovery), which loads packs on import; build the schema
    first so later tests that read pack data find it."""
    assert check.check() == []
