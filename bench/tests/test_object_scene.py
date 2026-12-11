# SPDX-License-Identifier: AGPL-3.0-or-later
"""The object-scene library prompt, its rubric and eval set, and the GenEval adapter that uses them."""
from __future__ import annotations

import copy
import json

import pytest

from bench import adapters, object_scene, register, runner


@pytest.fixture(scope="module")
def lib():
    from studio.library import loader, tool
    return loader.load(tool.sqlite_path(tool.library_dir()))


def test_variables_for_each_geneval_kind():
    v = object_scene.variables
    one = v({"include": [{"class": "bench", "count": 1}], "prompt": "a photo of a bench"})
    assert one == {"style": object_scene.STYLE, "subject": "A photo of a bench",
                   "count": "Exactly one bench, no more and no fewer",
                   "colour": "Every object keeps its natural colours", "position": "Every object is fully in frame"}
    assert v({"include": [{"class": "clock", "count": 2}]})["count"] == "Exactly two clocks, no more and no fewer"
    assert v({"include": [{"class": "wine glass", "count": 1, "color": "purple"},
                          {"class": "apple", "count": 1, "color": "black"}]})["colour"] == \
        "The wine glass is purple and the apple is black"
    pos = v({"include": [{"class": "teddy bear", "count": 1},
                         {"class": "dog", "count": 1, "position": ["right of", 0]}]})
    assert pos["position"] == "The dog is to the right of the teddy bear, as the viewer sees it"
    assert pos["count"] == "Exactly one teddy bear and exactly one dog, no more and no fewer"
    assert object_scene.describe([{"class": "teddy bear", "count": 1},
                                  {"class": "dog", "count": 1, "position": ["right of", 0]}]) == \
        "a photo of a dog right of a teddy bear"
    assert [object_scene.plural(w) for w in ("bus", "person", "knife", "sandwich", "toothbrush", "cherry")] == \
        ["buses", "people", "knives", "sandwiches", "toothbrushes", "cherries"]
    with pytest.raises(ValueError):
        v({"include": []})


def test_library_has_the_prompt_rubric_set_and_a_labelled_placeholder_baseline(lib):
    live = lib.live_prompt_version(object_scene.PROMPT_KEY)
    assert set(live.variables) == {"style", "subject", "count", "colour", "position"}
    rv = lib.live_rubric_version(object_scene.RUBRIC_KEY)
    assert {c["key"] for c in rv.criteria} == {"objects", "count", "colour", "position", "clean"}
    assert sum(float(c["weight"]) for c in rv.criteria) == pytest.approx(1.0)
    s = lib.eval_sets[object_scene.SET]
    assert (s.prompt_key, s.rubric_key) == (object_scene.PROMPT_KEY, object_scene.RUBRIC_KEY)
    cases = lib.eval_cases[object_scene.SET]
    assert len(cases) == 12
    assert {c.inputs["tag"] for c in cases} == {"single_object", "two_object", "counting", "colors", "position",
                                               "color_attr"}
    assert sorted(c.inputs["name"] for c in cases if c.inputs["critical"]) == [
        "count-four-candles", "count-three-lemons", "position-fox-left-of-barrel", "position-lamp-above-piano"]
    base = lib.baseline(object_scene.SET, live.id)
    assert base is not None and base.cases == 12
    assert lib.judges[base.judge_key].judge_model == "fake"     # placeholder: mock pictures and the fake judge


def test_every_case_renders_with_every_variable_filled(lib):
    from studio.prompts.resolve import _from_library
    live = lib.live_prompt_version(object_scene.PROMPT_KEY)
    for c in lib.eval_cases[object_scene.SET]:
        given = c.inputs["variables"]
        assert all(str(given[k]).strip() for k in live.variables), c.inputs["name"]
        text = _from_library(live).render(**given)
        assert "Nothing else is in frame" in text and given["count"] in text and "{{" not in text


def test_add_is_idempotent_and_appends_only():
    from studio.library import tool
    rows = tool.load_rows()
    before = copy.deepcopy(rows)
    assert object_scene.add(rows) == []
    assert rows == before
    fresh = {k: [r for r in v if r.get("set_key", r.get("key")) != object_scene.SET] if k in ("eval_sets", "eval_cases")
             else v for k, v in copy.deepcopy(before).items()}
    added = object_scene.add(fresh)
    assert added[0] == f"eval_sets {object_scene.SET}" and len(added) == 13
    assert [json.loads(c["inputs"])["name"] for c in fresh["eval_cases"] if c["set_key"] == object_scene.SET] == \
        [c["name"] for c in object_scene.CASES]


def test_offline_replay_of_the_set_passes():
    from studio.evals import offline
    (r,) = offline.run(sets=[object_scene.SET])
    assert r.status == "pass", r.message
    assert r.cases == 12


def test_geneval_plans_through_the_object_scene_prompt(tmp_path, monkeypatch, lib):
    repo = tmp_path / "geneval"
    (repo / "prompts").mkdir(parents=True)
    rows = [{"tag": "counting", "include": [{"class": "clock", "count": 2}],
             "exclude": [{"class": "clock", "count": 3}], "prompt": "a photo of two clocks"},
            {"tag": "position", "include": [{"class": "teddy bear", "count": 1},
                                            {"class": "dog", "count": 1, "position": ["right of", 0]}],
             "prompt": "a photo of a dog right of a teddy bear"}]
    (repo / "prompts" / "evaluation_metadata.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setenv("BENCH_GENEVAL_DIR", str(repo))
    p = runner.plan(register.require("geneval"), adapters.get("geneval"), model_id="mock:image", lib=lib)
    assert p.prompt_key == "image.object-scene" and p.rubric["key"] == "object-scene-basics"
    assert [c.plain_prompt for c in p.cases] == ["a photo of two clocks", "a photo of a dog right of a teddy bear"]
    assert "Exactly two clocks, no more and no fewer" in p.cases[0].studio_prompt
    assert "The dog is to the right of the teddy bear" in p.cases[1].studio_prompt
    assert p.presets == []
