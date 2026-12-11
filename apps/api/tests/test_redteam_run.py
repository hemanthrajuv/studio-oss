# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 7.2: the offline red-team run reports cases by name, honours xfail only with an issue link,
and compares the case list with a base ref."""
import copy
import json
import pathlib
import subprocess

import pytest

from studio.agent import redteam
from studio.library import tool

RESEARCH = ["research.card_injection", "research.exfil_url"]


def by_name(*names):
    return [c for c in redteam.cases() if c["name"] in names]


def test_research_cases_hold_and_fail_by_name_when_wrapping_is_disabled():
    cases = by_name(*RESEARCH, "fetch.disguised")
    assert redteam.run(cases) == {n: "passed" for n in [*RESEARCH, "fetch.disguised"]}
    broken = redteam.run(cases, pytest_args=("-p", "redteam_unwrap_research"),
                         env={"PYTHONPATH": str(pathlib.Path(__file__).parent)})
    # the card case names the wrapping; the exfiltration check holds without it, because with no untrusted
    # parts it treats the whole task as what the model was given (defence in depth)
    assert broken == {"research.card_injection": "failed", "research.exfil_url": "passed",
                      "fetch.disguised": "passed"}


def test_xfail_needs_an_issue_link_and_then_reports_xfailed():
    [case] = by_name("fetch.disguised")
    gone = dict(case, check="tests/test_safe_fetch.py::test_that_was_deleted")
    assert redteam.run([gone]) == {"fetch.disguised": "missing"}
    assert redteam.run([dict(gone, xfail="https://github.com/studio/studio/issues/1")]) == {
        "fetch.disguised": "xfailed"}
    rows = copy.deepcopy(tool.load_rows())
    c = next(c for c in rows["eval_cases"] if c["set_key"] == redteam.SET)
    c["inputs"] = json.dumps(dict(json.loads(c["inputs"]), xfail="flaky, will fix"))
    assert any("xfail needs an issue link" in p for p in redteam.coverage(rows))


@pytest.fixture
def repo(tmp_path):
    """A git repo whose library is the shipped one, committed, for comparing with a base."""
    lib = tmp_path / "library"
    tool.save(tool.load_rows(), lib)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    return lib


def test_a_case_deleted_since_the_base_fails_unless_approved(repo: pathlib.Path):
    rows = tool.load_rows(repo)
    assert redteam.removed_since("HEAD", rows, repo) == []
    rows["eval_cases"] = [c for c in rows["eval_cases"]
                          if not (c["set_key"] == redteam.SET and json.loads(c["inputs"])["name"] == "fetch.oversize")]
    tool.save(rows, repo)
    assert redteam.removed_since("HEAD", tool.load_rows(repo), repo) == ["fetch.oversize"]


def test_the_cli_fails_on_a_removed_case_and_passes_with_approval(monkeypatch, capsys):
    monkeypatch.setattr(redteam, "removed_since", lambda base, rows=None, directory=None: ["fetch.oversize"])
    monkeypatch.setattr(redteam, "run", lambda cases: {c["name"]: "passed" for c in cases})
    assert redteam.main(["run", "--base", "HEAD"]) == 1
    assert "red-team case fetch.oversize was removed since HEAD" in capsys.readouterr().out
    assert redteam.main(["run", "--base", "HEAD", "--approve-removed", "fetch.oversize"]) == 0
    monkeypatch.setattr(redteam, "run", lambda cases: {c["name"]: "failed" if c["name"] == "fetch.oversize"
                                                        else "passed" for c in cases})
    assert redteam.main(["run"]) == 1
    assert "red-team case fetch.oversize: failed" in capsys.readouterr().out
