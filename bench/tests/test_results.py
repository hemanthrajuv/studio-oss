# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.3: the results writer and the generated docs page, on fixture results; a run with negative lift is
published exactly like one with positive lift."""
from __future__ import annotations

import json

import pytest

from bench import results


def _facts(model: str, started: str) -> dict:
    return {"benchmark": {"key": "geneval", "name": "GenEval", "version": "djghosh13/geneval@af4902f (553 prompts)",
                          "source_url": "https://github.com/djghosh13/geneval", "licence": "MIT",
                          "scorer": "evaluate_images.py", "checked_on": "2026-12-11", "checked_by": "test"},
            "adapter": "geneval", "scorer_version": "geneval@af4902f evaluate_images.py", "model": model,
            "provider": "mock", "settings": {"width": 1024, "height": 1024, "params": {}, "first_seed": 1000,
                                             "max_retries": 2, "retry_seed_step": 1_000_000},
            "studio": {"commit": "abc1234", "prompt_key": "keyframe.still", "prompt_version": "v1",
                       "prompt_version_id": "pv-1", "rubric": {"key": "keyframe-basics", "version": 1},
                       "judge_model": "judge-x", "presets": [{"key": "camera-presets/lens-50", "pack_version": "1.0.0"}]},
            "started_at": started, "finished_at": started}


def _rows(pairs: list[tuple[float, float]], retries: int = 0) -> list[dict]:
    return [{"id": f"{n:05d}", "seed": 1000 + n,
             "plain": {"prompt": "a photo of a cow", "score": p, "cost_usd": 0.01},
             "studio": {"prompt": "studio prompt", "score": s, "retries": retries, "attempts": [],
                        "cost_usd": 0.01 * (1 + retries), "judge_cost_usd": 0.002}, "lift": round(s - p, 4)}
            for n, (p, s) in enumerate(pairs)]


@pytest.fixture
def two_runs(tmp_path):
    """Fixture results: one run where Studio wins clearly and one where it loses clearly."""
    root = tmp_path / "results"
    up = results.write(root / "2026-12-01-geneval-model-a", _rows([(0, 1)] * 6 + [(1, 1)] * 4, retries=1),
                       _facts("model-a", "2026-12-01T10:00:00+00:00"), 1.25)
    down = results.write(root / "2026-12-02-geneval-model-b", _rows([(1, 0)] * 7 + [(0, 0)] * 3),
                         _facts("model-b", "2026-12-02T10:00:00+00:00"), 0.75)
    return root, up, down


def test_paired_bootstrap_is_repeatable_and_brackets_the_mean():
    plain, studio = [0.2, 0.5, 0.4, 0.9, 0.1], [0.3, 0.7, 0.4, 0.8, 0.6]
    a, b = results.paired_bootstrap(plain, studio), results.paired_bootstrap(plain, studio)
    assert a == b
    assert a["ci95"][0] <= a["mean"] <= a["ci95"][1]
    assert a["mean"] == pytest.approx(0.14)
    with pytest.raises(ValueError):
        results.paired_bootstrap([1.0], [])


def test_writer_files_and_summary(two_runs):
    root, up, down = two_runs
    folder = root / "2026-12-01-geneval-model-a"
    lines = (folder / "items.jsonl").read_text().splitlines()
    assert len(lines) == 10 and json.loads(lines[0])["plain"]["score"] == 0
    s = json.loads((folder / "summary.json").read_text())
    assert s == up
    assert s["means"] == {"plain": 0.4, "studio": 1.0} and s["lift"]["mean"] == 0.6
    assert s["lift"]["ci95"][0] > 0 and s["verdict"] == "Studio higher"
    assert s["retries"] == {"total": 10, "items_retried": 10}
    assert s["cost_usd"] == {"estimate_max": 1.25, "actual": pytest.approx(0.32)}
    m = (folder / "method.md").read_text()
    for needed in ("djghosh13/geneval@af4902f", "`model-a`", "commit `abc1234`", "keyframe.still", "v1",
                   "camera-presets/lens-50 (1.0.0)", "keyframe-basics", "up to\n  2 retries", "**Studio higher**",
                   "--max-retries 2 --seed 1000 --yes", "**1 picture per\narm is scored**"):
        assert needed in m, needed


def test_negative_lift_is_published_the_same_way(two_runs, tmp_path):
    root, up, down = two_runs
    assert down["lift"]["mean"] == -0.7 and down["lift"]["ci95"][1] < 0 and down["verdict"] == "Studio lower"
    for name in ("items.jsonl", "summary.json", "method.md"):
        assert (root / "2026-12-02-geneval-model-b" / name).is_file()
    docs = results.publish(root, tmp_path / "docs" / "benchmarks" / "index.md")
    page = docs.read_text()
    rows = [line for line in page.splitlines() if line.startswith("| 2026-")]
    assert len(rows) == 2                                    # neither run is left out
    assert rows[0].startswith("| 2026-12-02-geneval-model-b")    # newest first, whatever the result
    assert "-0.7 [" in rows[0] and "Studio lower" in rows[0]
    assert "+0.6 [" in rows[1] and "Studio higher" in rows[1]
    assert rows[0].count("|") == rows[1].count("|")
    assert "| Samples per arm |" in page and all(" | 10 | 1 | " in r for r in rows)
    for row, folder in zip(rows, ("2026-12-02-geneval-model-b", "2026-12-01-geneval-model-a")):
        for name in ("items.jsonl", "summary.json", "method.md"):
            link = f"../../results/{folder}/{name}"
            assert f"({link})" in row and (docs.parent / link).resolve().is_file()


def test_docs_page_without_runs(tmp_path):
    page = results.index(tmp_path / "empty", tmp_path / "index.md")
    assert "No runs are published yet." in page and "| Run |" not in page


def test_committed_docs_page_is_generated_from_the_committed_results():
    assert results.DOCS.read_text() == results.index(), "run `python -m bench publish` and commit the page"
