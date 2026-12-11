# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.2: the paired runner on bench/fixtures/tiny with the mock provider: both scores per item, same model, seed
and settings, no run without --yes, no network."""
from __future__ import annotations

import json
import socket

import pytest

from bench import __main__ as cli
from bench import adapters, register, runner
from bench.tests.conftest import TINY_REGISTER, NoNetwork, ScriptedJudge


def _run(tmp_path, judge, *extra, yes=True):
    said: list[str] = []
    args = ["--register", str(TINY_REGISTER), "run", "tiny", "--model", "mock:image", "--width", "256",
            "--height", "256", "--out", str(tmp_path / "run"), "--docs", str(tmp_path / "docs" / "index.md"),
            *extra] + (["--yes"] if yes else [])
    return cli.main(args, llm=judge, out=said.append), said


def test_no_run_without_yes(tmp_path, generations, judge):
    code, said = _run(tmp_path, judge, yes=False)
    assert code == 2
    assert said[0] == "Estimate:" and any("5 item(s) x 2 arms" in s for s in said)
    assert said[-1].startswith("Not run: nothing was generated")
    assert generations == [] and judge.calls == []
    assert not (tmp_path / "run").exists()


def test_runner_itself_refuses_without_yes(tmp_path):
    entry = register.require("tiny", TINY_REGISTER)
    p = runner.plan(entry, adapters.get("tiny"), model_id="mock:image", limit=1)
    with pytest.raises(runner.NotApproved):
        runner.run(p, None, None, None, tmp_path / "run", yes=False)
    assert not (tmp_path / "run").exists()


def test_paired_run_scores_both_arms_with_the_same_model_seed_and_settings(tmp_path, generations, judge):
    code, said = _run(tmp_path, judge)
    assert code == 0, said
    rows = [json.loads(line) for line in (tmp_path / "run" / "items.jsonl").read_text().splitlines()]
    assert [r["id"] for r in rows] == ["t1", "t2", "t3", "t4", "t5"]
    for r in rows:
        assert isinstance(r["plain"]["score"], float) and isinstance(r["studio"]["score"], float)
        assert r["lift"] == pytest.approx(r["studio"]["score"] - r["plain"]["score"], abs=1e-4)
        assert r["studio"]["prompt"] != r["plain"]["prompt"]
        assert "camera at the subject's eye level" in r["studio"]["prompt"]          # preset chip phrase
        assert (tmp_path / "run" / r["plain"]["picture"]).is_file()
    # one plain and one Studio request per item (every Studio attempt passed): identical but for the prompt
    assert len(generations) == 10
    for plain, studio in zip(generations[0::2], generations[1::2]):
        assert plain.prompt != studio.prompt
        assert (plain.model_id, plain.seed, plain.width, plain.height, plain.params, plain.operation) == \
               (studio.model_id, studio.seed, studio.width, studio.height, studio.params, studio.operation)
    assert [g.seed for g in generations[0::2]] == [1000, 1001, 1002, 1003, 1004]
    assert len(judge.calls) == 5 and all(c.feature == runner.JUDGE_FEATURE for c in judge.calls)
    summary = json.loads((tmp_path / "run" / "summary.json").read_text())
    assert summary["items"] == 5 and summary["model"] == "mock:image"
    assert summary["studio"]["prompt_key"] == "keyframe.still"
    assert summary["studio"]["presets"][0]["key"] == "camera-presets/angle-eye"
    assert (tmp_path / "docs" / "index.md").read_text().count("| run |") == 1


def test_rubric_retry_uses_the_next_seed_and_is_counted(tmp_path, generations):
    judge = ScriptedJudge(fail=("item t2, attempt 1",))
    code, said = _run(tmp_path, judge, "--limit", "2")
    assert code == 0, said
    rows = {json.loads(x)["id"]: json.loads(x) for x in (tmp_path / "run" / "items.jsonl").read_text().splitlines()}
    t2 = rows["t2"]["studio"]
    assert t2["retries"] == 1
    assert [a["passed"] for a in t2["attempts"]] == [False, True]
    assert t2["kept_seed"] == 1001 + runner.RETRY_SEED_STEP
    assert rows["t1"]["studio"]["retries"] == 0
    summary = json.loads((tmp_path / "run" / "summary.json").read_text())
    assert summary["retries"] == {"total": 1, "items_retried": 1}
    assert len(generations) == 5   # 2 plain + 3 Studio


def test_retries_exhausted_keeps_the_best_judged(tmp_path, generations):
    judge = ScriptedJudge(fail=("item t1",))
    code, _ = _run(tmp_path, judge, "--limit", "1", "--max-retries", "2")
    assert code == 0
    t1 = json.loads((tmp_path / "run" / "items.jsonl").read_text().splitlines()[0])["studio"]
    assert t1["retries"] == 2 and not any(a["passed"] for a in t1["attempts"])
    assert t1["kept_seed"] == 1000           # all tied at 0: the first stays


def test_studio_prompt_the_items_cannot_fill_is_refused(tmp_path, generations, judge):
    code, said = _run(tmp_path, judge, "--studio-prompt", "keyframe.edit")
    assert code == 2 and "cannot fill keyframe.edit" in said[0]
    assert generations == []


def test_unknown_preset_is_refused(tmp_path, generations, judge):
    code, said = _run(tmp_path, judge, "--preset", "camera-presets/nope")
    assert code == 2 and "no installed preset camera-presets/nope" in said[0]
    assert generations == []


def test_the_network_is_closed_during_harness_tests():
    with pytest.raises(NoNetwork):
        socket.create_connection(("example.com", 80))
