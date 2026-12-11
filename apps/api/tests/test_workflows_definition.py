# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 1.2: the studio.workflow/1 definition and each refusal named in the workflow-templates spec."""
import copy

import pytest

from studio.workflows import definition
from studio.workflows.definition import DefinitionError

GOOD = {
    "schema": "studio.workflow/1",
    "steps": [
        {"key": "premise", "kind": "dev.premise.draft", "model": "claude-sonnet-5-5", "inputs": {"idea": "project.idea"},
         "gate": {"type": "judge", "rubric_id": "story-rubric", "pass_score": 0.7}},
        {"key": "script", "kind": "dev.script.draft", "after": ["premise"],
         "inputs": {"premise": "steps.premise.output"}, "gate": {"type": "human", "stage_gate": "B"}},
        {"key": "critique", "kind": "dev.script.critique", "after": ["script"],
         "inputs": {"script": "steps.script.output"}},
    ],
    "defaults": {"max_rounds": 3},
}


def refused(raw) -> list[dict]:
    with pytest.raises(DefinitionError) as e:
        definition.validate(raw)
    return e.value.problems


def edit(fn):
    d = copy.deepcopy(GOOD)
    fn(d)
    return d


def test_valid_definition_passes_and_keeps_order():
    d = definition.validate(GOOD)
    assert [s.key for s in definition.order(d)] == ["premise", "script", "critique"]
    assert d.dump()["schema"] == "studio.workflow/1" and d.steps[0].gate.pass_score == 0.7


def test_unknown_step_kind_is_named():
    [p] = refused(edit(lambda d: d["steps"][2].update(kind="dev.script.polish")))
    assert p["step"] == "critique" and p["field"] == "kind" and "unknown step kind" in p["problem"]


def test_depends_on_missing_step():
    [p] = refused(edit(lambda d: d["steps"][1].update(after=["idea"], inputs={"premise": "project.premise"})))
    assert p["step"] == "script" and "does not exist" in p["problem"]


def test_depends_on_a_later_step():
    def f(d):
        d["steps"][0]["after"] = ["critique"]
    problems = refused(edit(f))
    assert any(p["step"] == "premise" and "comes later" in p["problem"] for p in problems)


def test_required_input_unconnected():
    [p] = refused(edit(lambda d: d["steps"][1].update(inputs={})))
    assert p["step"] == "script" and p["field"] == "inputs.premise" and "not connected" in p["problem"]


def test_input_from_a_step_it_does_not_come_after():
    [p] = refused(edit(lambda d: d["steps"][2].update(after=["premise"])))
    assert p["step"] == "critique" and "does not come after" in p["problem"]


def test_input_of_the_wrong_type():
    [p] = refused(edit(lambda d: d["steps"][2].update(after=["script", "premise"],
                                                     inputs={"script": "steps.premise.output"})))
    assert p["step"] == "critique" and "makes premise_version" in p["problem"]


def test_judge_gate_needs_rubric_and_pass_score():
    problems = refused(edit(lambda d: d["steps"][0].update(gate={"type": "judge"})))
    assert {p["field"] for p in problems} == {"gate.rubric_id", "gate.pass_score"}
    assert all(p["step"] == "premise" for p in problems)


def test_unknown_rubric():
    [p] = refused(edit(lambda d: d["steps"][0]["gate"].update(rubric_id="no-such-rubric")))
    assert "no rubric" in p["problem"]


def test_prompt_on_a_kind_without_prompts_and_unknown_models():
    problems = refused(edit(lambda d: d["steps"][0].update(prompt={"prompt_id": "keyframe.still"}, model="gpt-x")))
    fields = {p["field"] for p in problems}
    assert fields == {"prompt", "model"}


def test_duplicate_keys_and_bad_shape():
    problems = refused(edit(lambda d: d["steps"][1].update(key="premise")))
    assert any("two steps" in p["problem"] for p in problems)
    problems = refused({"schema": "studio.workflow/1", "steps": [{"key": "a", "kind": "dev.premise.draft",
                                                                "colour": "red"}]})
    assert problems[0]["step"] == "a" and problems[0]["field"] == "colour"
    assert refused({"schema": "studio.workflow/2", "steps": []})


def test_cycle_is_refused_by_order():
    d = definition.parse(edit(lambda d: d["steps"][0].update(after=["critique"])))
    with pytest.raises(DefinitionError):
        definition.order(d)
