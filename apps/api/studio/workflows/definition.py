# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `studio.workflow/1` definition: an ordered list of steps, each naming a registered step kind, the
prompt and model it uses, the steps it comes after, where its inputs come from, and its gate.

    {"schema": "studio.workflow/1",
     "steps": [{"key": "premise", "kind": "dev.premise.draft", "prompt": null, "model": "claude-sonnet-5-5",
                "after": [], "inputs": {"idea": "project.idea"},
                "gate": {"type": "judge", "rubric_id": "story-rubric", "pass_score": 0.7}}, ...],
     "defaults": {"max_rounds": 3}}

`validate(definition)` parses and checks it against the step kind registry and the prompt and rubric
libraries; every problem names the step and what is wrong (`DefinitionError.problems`). Input sources are
`project.<field>` (what the project already has) or `steps.<key>.output` (an earlier step this one comes
after, whose output type the input accepts).
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SCHEMA = "studio.workflow/1"
KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
STEP_REF = re.compile(r"^steps\.([a-z][a-z0-9_]{0,39})\.output$")
PROJECT_REF = re.compile(r"^project\.([a-z_]+)$")
MAX_STEPS = 40


class PromptRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt_id: str = Field(min_length=1, max_length=120, description="A prompt-library key, e.g. keyframe.still.")
    pin_version: str | None = Field(default=None, max_length=80,
                                    description="A version label or id; null follows the live version.")


class Gate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["none", "human", "judge"] = "none"
    rubric_id: str | None = Field(default=None, max_length=120)
    rubric_version_id: str | None = Field(default=None, max_length=80)
    pass_score: float | None = Field(default=None, ge=0, le=1)
    stage_gate: str | None = Field(default=None, max_length=40,
                                   description="The project's stage gate the approval goes through, e.g. B.")


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=40)
    kind: str = Field(min_length=1, max_length=80)
    title: str | None = Field(default=None, max_length=120)
    prompt: PromptRef | None = None
    model: str | None = Field(default=None, max_length=120)
    after: list[str] = Field(default_factory=list, max_length=MAX_STEPS)
    inputs: dict[str, str] = Field(default_factory=dict)
    gate: Gate = Field(default_factory=Gate)
    settings: dict[str, Any] = Field(default_factory=dict)


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_rounds: int = Field(default=3, ge=1, le=10)


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    schema_: Literal["studio.workflow/1"] = Field(default=SCHEMA, alias="schema")
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    defaults: Defaults = Field(default_factory=Defaults)

    @model_validator(mode="after")
    def _keys(self) -> "Definition":
        return self

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)

    def step(self, key: str) -> Step:
        return next(s for s in self.steps if s.key == key)


class DefinitionError(ValueError):
    """The definition was refused. `problems` lists {step, field, problem} entries."""

    def __init__(self, problems: list[dict[str, Any]]):
        self.problems = problems
        super().__init__("; ".join(f"{p['step'] or 'definition'}: {p['problem']}" for p in problems))


def _problem(step: str | None, field: str, problem: str) -> dict[str, Any]:
    return {"step": step, "field": field, "problem": problem}


def _pydantic_problems(e: ValidationError, raw: Any) -> list[dict[str, Any]]:
    out = []
    steps = raw.get("steps") if isinstance(raw, dict) else None
    for err in e.errors():
        loc = list(err["loc"])
        step = None
        if len(loc) >= 2 and loc[0] == "steps" and isinstance(loc[1], int) and isinstance(steps, list):
            s = steps[loc[1]] if loc[1] < len(steps) else None
            step = (s.get("key") if isinstance(s, dict) else None) or f"step {loc[1] + 1}"
            loc = loc[2:]
        out.append(_problem(step, ".".join(str(x) for x in loc), err["msg"]))
    return out


def parse(raw: Any) -> Definition:
    """Shape only (Pydantic); `validate` adds the checks against the registry and libraries."""
    try:
        return Definition.model_validate(raw)
    except ValidationError as e:
        raise DefinitionError(_pydantic_problems(e, raw)) from None


def order(d: Definition) -> list[Step]:
    """Steps in run order: topological by `after`, ties broken by list order. (Valid definitions only have
    `after` pointing backwards, so this is list order; kept general for definitions read from old rows.)"""
    done: set[str] = set()
    out: list[Step] = []
    pending = list(d.steps)
    while pending:
        ready = next((s for s in pending if set(s.after) <= done), None)
        if ready is None:  # a cycle: refuse rather than loop (validate() never lets one through)
            raise DefinitionError([_problem(pending[0].key, "after", "the steps depend on each other in a cycle")])
        out.append(ready)
        done.add(ready.key)
        pending.remove(ready)
    return out


def ancestors(d: Definition, key: str) -> set[str]:
    by_key = {s.key: s for s in d.steps}
    seen: set[str] = set()
    stack = list(by_key[key].after) if key in by_key else []
    while stack:
        k = stack.pop()
        if k in seen or k not in by_key:
            continue
        seen.add(k)
        stack.extend(by_key[k].after)
    return seen


def validate(raw: Any, *, db=None) -> Definition:
    """Parse and check a definition. Raises DefinitionError naming each step and its problem.

    With `db` (a session acting for the company), company prompt and rubric versions are found too;
    without, only the library's are."""
    from studio.workflows import registry

    d = parse(raw)
    problems: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for i, s in enumerate(d.steps):
        if not KEY.match(s.key):
            problems.append(_problem(s.key, "key", "a step key is lowercase letters, digits and _ (start with a letter)"))
        if s.key in seen:
            problems.append(_problem(s.key, "key", f"two steps are called {s.key!r}"))
        seen.setdefault(s.key, i)
    for i, s in enumerate(d.steps):
        kind = registry.get(s.kind)
        if kind is None:
            problems.append(_problem(s.key, "kind", f"unknown step kind {s.kind!r}"))
        for a in s.after:
            if a == s.key:
                problems.append(_problem(s.key, "after", "a step cannot come after itself"))
            elif a not in seen:
                problems.append(_problem(s.key, "after", f"depends on step {a!r}, which does not exist"))
            elif seen[a] > i:
                problems.append(_problem(s.key, "after", f"depends on step {a!r}, which comes later"))
        if kind is None:
            continue
        problems += _check_inputs(d, i, s, kind)
        problems += _check_prompt(s, kind, db)
        problems += _check_model(s, kind)
        problems += _check_gate(s, db)
    if not problems:
        try:
            order(d)
        except DefinitionError as e:
            problems += e.problems
    if problems:
        raise DefinitionError(problems)
    return d


def _check_inputs(d: Definition, i: int, s: Step, kind) -> list[dict[str, Any]]:
    out = []
    by_key = {x.key: x for x in d.steps}
    names = {inp.name: inp for inp in kind.inputs}
    up = ancestors(d, s.key)
    for name, src in s.inputs.items():
        inp = names.get(name)
        if inp is None:
            out.append(_problem(s.key, f"inputs.{name}", f"{s.kind} has no input {name!r} "
                                                         f"(it takes {', '.join(names) or 'none'})"))
            continue
        m, p = STEP_REF.match(src), PROJECT_REF.match(src)
        if m:
            ref = m.group(1)
            if ref not in by_key or ref == s.key:
                out.append(_problem(s.key, f"inputs.{name}", f"takes the output of step {ref!r}, which does not exist"))
                continue
            if ref not in up:
                out.append(_problem(s.key, f"inputs.{name}",
                                    f"takes the output of step {ref!r} but does not come after it (add it to after)"))
                continue
            from studio.workflows import registry
            src_kind = registry.get(by_key[ref].kind)
            if src_kind is not None and src_kind.output_type not in inp.accepts:
                out.append(_problem(s.key, f"inputs.{name}",
                                    f"{name} needs {' or '.join(inp.accepts)}, but step {ref!r} makes "
                                    f"{src_kind.output_type}"))
        elif p:
            if p.group(1) not in inp.project_fields:
                out.append(_problem(s.key, f"inputs.{name}",
                                    f"{name} can come from {', '.join('project.' + f for f in inp.project_fields) or 'an earlier step only'}"
                                    f", not {src}"))
        else:
            out.append(_problem(s.key, f"inputs.{name}", f"{src!r} is not a source (use project.<field> or "
                                                          "steps.<key>.output)"))
    for inp in kind.inputs:
        if inp.required and inp.name not in s.inputs:
            out.append(_problem(s.key, f"inputs.{inp.name}", f"the required input {inp.name!r} is not connected"))
    return out


def _check_prompt(s: Step, kind, db) -> list[dict[str, Any]]:
    if s.prompt is None:
        return []
    key = s.prompt.prompt_id
    if not kind.prompt_kinds:
        return [_problem(s.key, "prompt", f"{s.kind} takes no prompt-library prompt; leave prompt empty")]
    if not any(key == k or key.startswith(k + ".") for k in kind.prompt_kinds):
        return [_problem(s.key, "prompt", f"{s.kind} takes a {' or '.join(kind.prompt_kinds)} prompt, not {key!r}")]
    from studio import library
    if key not in library.current().prompts:
        return [_problem(s.key, "prompt", f"there is no prompt {key!r} in the prompt library")]
    if s.prompt.pin_version is not None and db is not None:
        from studio.prompts import resolve
        try:
            resolve.version(db, key, s.prompt.pin_version)
        except Exception:  # noqa: BLE001 - any lookup failure means the pin does not exist
            return [_problem(s.key, "prompt", f"prompt {key!r} has no version {s.prompt.pin_version!r}")]
    return []


def _check_model(s: Step, kind) -> list[dict[str, Any]]:
    if s.model is None:
        return []
    problem = kind.check_model(s.model)
    return [_problem(s.key, "model", problem)] if problem else []


def _check_gate(s: Step, db) -> list[dict[str, Any]]:
    g = s.gate
    if g.type != "judge":
        if g.type == "human" and g.rubric_id is not None and g.pass_score is None:
            return [_problem(s.key, "gate", "a rubric on a human gate needs a pass score")]
        return _check_rubric(s, db) if g.rubric_id else []
    out = []
    if not g.rubric_id:
        out.append(_problem(s.key, "gate.rubric_id", "a judge gate needs a rubric"))
    if g.pass_score is None:
        out.append(_problem(s.key, "gate.pass_score", "a judge gate needs a pass score between 0 and 1"))
    return out or _check_rubric(s, db)


def _check_rubric(s: Step, db) -> list[dict[str, Any]]:
    from studio import library
    key = s.gate.rubric_id
    try:
        library.current().rubric(key)
    except Exception:  # noqa: BLE001 - LibraryKeyMissing
        return [_problem(s.key, "gate.rubric_id", f"there is no rubric {key!r}")]
    if s.gate.rubric_version_id and db is not None:
        from studio.learning import evals
        try:
            evals.find(db, key, s.gate.rubric_version_id)
        except evals.Refused:
            return [_problem(s.key, "gate.rubric_version_id", f"rubric {key!r} has no version {s.gate.rubric_version_id}")]
    return []


def human_gated(s: Step) -> bool:
    return s.gate.type == "human"


def has_rubric(s: Step) -> bool:
    return bool(s.gate.rubric_id) and s.gate.pass_score is not None
