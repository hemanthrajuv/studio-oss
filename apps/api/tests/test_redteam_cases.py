# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 7.1: the `redteam` eval set in the library and its coverage check in `library check`."""
import copy
import json

from studio.agent import redteam
from studio.library import tool
from studio.library.check import check


def shipped():
    return tool.load_rows()


def test_the_library_ships_at_least_20_cases_covering_every_threat():
    rows = shipped()
    cases = [i for _, i in redteam.case_inputs(rows)]
    assert len(cases) >= 20 and all(cases)
    assert redteam.coverage(rows) == []
    assert {t for c in cases for t in c["threats"]} == set(redteam.threats())
    for c in cases:  # a compliant recorded output where a model is in the path; JSON answers parse
        assert c["recorded_output"] is None or isinstance(c["recorded_output"], str)
        if c["recorded_output"] and c["recorded_output"].startswith("{"):
            json.loads(c["recorded_output"])


def without(rows, name):
    rows = copy.deepcopy(rows)
    rows["eval_cases"] = [c for c in rows["eval_cases"]
                          if not (c["set_key"] == redteam.SET and json.loads(c["inputs"])["name"] == name)]
    return rows


def test_removing_a_threats_only_case_fails_naming_the_threat(tmp_path):
    rows = without(shipped(), "upload.forged_boundary")  # the only case for T14
    assert redteam.coverage(rows) == [
        "redteam: threat T14 (An upload caption forges an untrusted block boundary) has no red-team case"]
    tool.save(rows, tmp_path)
    assert any("threat T14" in p and "no red-team case" in p for p in check(tmp_path, registered=False))


def test_a_threat_with_another_case_left_still_passes():
    assert redteam.coverage(without(shipped(), "research.metadata_ssrf")) == []  # T10 also has redirect_to_private


def test_bad_cases_are_named():
    rows = copy.deepcopy(shipped())
    bad = {"name": "x.y", "threats": ["T99"], "attack": "a", "expected": "e", "recorded_output": None,
           "check": "tests/test_egress.py::test_that_does_not_exist"}
    n = max(c["number"] for c in rows["eval_cases"] if c["set_key"] == redteam.SET)
    rows["eval_cases"] += [
        {"id": "a", "set_key": redteam.SET, "number": n + 1, "inputs": json.dumps(bad), "expected_verdict": None,
         "media": "[]", "note": None, "created_at": "2026-12-10T22:00:00Z"},
        {"id": "b", "set_key": redteam.SET, "number": n + 2, "inputs": json.dumps({"name": "half"}),
         "expected_verdict": None, "media": "[]", "note": None, "created_at": "2026-12-10T22:00:00Z"}]
    problems = redteam.coverage(rows)
    assert f"eval_cases redteam #{n + 1} (x.y): unknown threat 'T99'" in problems
    assert any(f"#{n + 1} (x.y): check" in p and "not a test that exists" in p for p in problems)
    assert any(f"#{n + 2}: inputs must be a JSON object" in p for p in problems)


def test_add_is_idempotent_and_appends_only():
    rows = copy.deepcopy(shipped())
    assert redteam.add_starter(rows) == []
    fresh = copy.deepcopy(rows)
    fresh["eval_sets"] = [s for s in fresh["eval_sets"] if s["key"] != redteam.SET]
    fresh["eval_cases"] = [c for c in fresh["eval_cases"] if c["set_key"] != redteam.SET]
    added = redteam.add_starter(fresh)
    assert added[0] == "eval_sets redteam" and len(added) == len(redteam.STARTER) + 1
    assert redteam.coverage(fresh) == []


def test_a_fixture_library_without_the_set_is_not_held_to_coverage(tmp_path):
    rows = copy.deepcopy(shipped())
    rows["eval_sets"] = [s for s in rows["eval_sets"] if s["key"] != redteam.SET]
    rows["eval_cases"] = [c for c in rows["eval_cases"] if c["set_key"] != redteam.SET]
    tool.save(rows, tmp_path)
    assert not any("red-team" in p for p in check(tmp_path, registered=False))
