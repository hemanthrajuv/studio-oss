# SPDX-License-Identifier: AGPL-3.0-or-later
"""The content-pack format: one Pydantic model for the manifest and one per entry kind.

A pack is a folder:

    packs/<name>/pack.yaml          manifest: name, version, licence, description (+ title, maintainers,
                                    sources, files)
    packs/<name>/entries/**/*.yaml  entries (a YAML file holds one entry, or `entries: [...]`)
    packs/<name>/entries/**/*.md    entries as Markdown with YAML front matter; the body is the `text`
    packs/<name>/tests/*.yaml       declarative pack tests (see `studio.packs.checks`)

A manifest may list its entry files explicitly with `files:` (paths relative to the pack); the story packs
of development-stages do this and keep their files at the pack root.

Every entry has `id`, `kind`, `title` and at least one source. Kinds: preset, rubric, prompt, scenario,
benchmark, note, salvage_ladder (added by takes-and-edits: the salvage menu order, see its design.md).
Unknown fields are refused so a typo is caught rather than ignored.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Any, Literal

from pydantic import (AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field, HttpUrl,
                      field_validator, model_validator)

SLUG = r"^[a-z0-9][a-z0-9._-]*$"
Slug = Annotated[str, Field(pattern=SLUG, max_length=120)]
Text = Annotated[str, Field(min_length=1)]

KINDS = ("preset", "rubric", "prompt", "scenario", "benchmark", "note", "salvage_ladder")
PRESET_GROUPS = ("size", "angle", "lens", "move", "light")
# Shot-plan fields a preset or a scenario may match on (preproduction-and-references `shots`, plus
# `people`, the number of people in frame, and `output`, keyframe or take).
PRESET_MATCH_FIELDS = ("size", "angle", "lens_mm", "move")
SCENARIO_MATCH_FIELDS = ("size", "angle", "lens_mm", "move", "seconds", "people", "has_text", "output")

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)


SOURCE_FIELDS = ("title", "url", "note", "accessed")


def _source_from_string(v: Any) -> Any:
    """A bare string is a citation (book, lecture) with no link. An unquoted YAML citation holding
    ": " ("Lisa Cron, Wired for Story (2012): the reader...") parses as a one-key mapping; read it back
    as the string it was meant to be."""
    if isinstance(v, str):
        return {"title": v}
    if isinstance(v, dict) and len(v) == 1:
        (k, val), = v.items()
        if k not in SOURCE_FIELDS and isinstance(k, str) and isinstance(val, str):
            return {"title": f"{k}: {val}"}
    return v


class Source(_Strict):
    title: Text
    url: HttpUrl | None = None
    note: str | None = None
    accessed: dt.date | None = None


SourceIn = Annotated[Source, BeforeValidator(_source_from_string)]


def _version_str(v: Any) -> Any:
    return str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


class Manifest(_Strict):
    name: Slug
    id: Slug | None = None  # older packs (development-stages) also carry `id`; it must equal `name`
    title: str | None = None
    version: Annotated[str, BeforeValidator(_version_str), Field(min_length=1)]
    licence: Text
    description: Text
    maintainers: list[str] = []
    sources: list[SourceIn] = []
    files: list[str] | None = None

    @model_validator(mode="after")
    def _id_matches_name(self) -> Manifest:
        if self.id is not None and self.id != self.name:
            raise ValueError(f"id {self.id!r} must equal name {self.name!r}")
        return self


class EntryBase(_Strict):
    id: Slug
    kind: str
    title: Text
    sources: Annotated[list[SourceIn], Field(min_length=1)]
    tags: list[str] = []


# --- kinds -----------------------------------------------------------------------------------------

MatchValue = str | int | float | bool


class Range(_Strict):
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Range:
        if self.min is None and self.max is None:
            raise ValueError("a range needs min, max or both")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min is above max")
        return self


class Preset(EntryBase):
    kind: Literal["preset"]
    group: Literal[PRESET_GROUPS]  # type: ignore[valid-type]
    label: Text
    phrase: Text
    why: Text
    match: dict[Literal[PRESET_MATCH_FIELDS], list[MatchValue]] = {}  # type: ignore[valid-type]


class Criterion(_Strict):
    key: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]*$",
                              validation_alias=AliasChoices("key", "id"))]
    name: Text
    question: str | None = None
    how: str | None = None
    guidance: str | None = None
    weight: Annotated[float, Field(gt=0)]
    critical: bool = False
    source: SourceIn | None = None

    @model_validator(mode="after")
    def _says_how(self) -> Criterion:
        if not (self.question or self.how or self.guidance):
            raise ValueError(f"criterion {self.key!r} needs a question, how or guidance")
        return self


class Rubric(EntryBase):
    kind: Literal["rubric"]
    version: int | None = None
    pass_threshold: Annotated[float, Field(gt=0, le=1,
                                           validation_alias=AliasChoices("pass_threshold", "pass_mark"))]
    applies_to: list[str] = []
    scale: str | None = None
    criteria: Annotated[list[Criterion], Field(min_length=1)]

    @field_validator("criteria")
    @classmethod
    def _unique_keys(cls, v: list[Criterion]) -> list[Criterion]:
        keys = [c.key for c in v]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ValueError(f"criterion keys repeat: {', '.join(dupes)}")
        return v

    def weight_sum(self) -> float:
        return sum(c.weight for c in self.criteria)


class Prompt(EntryBase):
    kind: Literal["prompt"]
    key: Slug
    scenario: Slug | None = None
    model_families: Annotated[list[Text], Field(min_length=1)]
    text: Text
    variables: list[Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]] = []
    samples: list[dict[str, str]] = []

    @model_validator(mode="after")
    def _variables_match_text(self) -> Prompt:
        used = set(PLACEHOLDER.findall(self.text))
        declared = set(self.variables)
        if used - declared:
            raise ValueError(f"text uses undeclared variables: {', '.join(sorted(used - declared))}")
        if declared - used:
            raise ValueError(f"declared variables not in the text: {', '.join(sorted(declared - used))}")
        return self

    def render(self, values: dict[str, str]) -> str:
        missing = [v for v in self.variables if v not in values]
        if missing:
            raise KeyError(f"no value for {', '.join(missing)}")
        return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), self.text)


class Scenario(EntryBase):
    kind: Literal["scenario"]
    key: Slug
    label: Text
    description: str | None = None
    match: dict[Literal[SCENARIO_MATCH_FIELDS], list[MatchValue] | Range] = {}  # type: ignore[valid-type]
    priority: int = 0
    default: bool = False

    @model_validator(mode="after")
    def _matches_or_default(self) -> Scenario:
        if not self.match and not self.default:
            raise ValueError("a scenario needs match rules unless it is the default")
        return self


class Benchmark(EntryBase):
    kind: Literal["benchmark"]
    scenario: Slug
    model: Text
    benchmark: Text
    metric: Text
    score: float
    date: dt.date
    higher_is_better: bool = True
    note: str | None = None


class Note(EntryBase):
    kind: Literal["note"]
    text: Text
    stage: str | None = None


# Salvage ops a take can be fixed with, cheapest first (takes-and-edits salvage spec).
SALVAGE_OPS = ("retrim", "punch_in", "flip", "insert", "reseed", "reroll")


class SalvageStep(_Strict):
    op: Literal[SALVAGE_OPS]  # type: ignore[valid-type]
    why: Text


class SalvageLadder(EntryBase):
    """The order the salvage menu offers its options in. Ops left out keep the built-in order after the
    listed ones, so the menu always offers every option."""
    kind: Literal["salvage_ladder"]
    steps: Annotated[list[SalvageStep], Field(min_length=1)]

    @field_validator("steps")
    @classmethod
    def _unique_ops(cls, v: list[SalvageStep]) -> list[SalvageStep]:
        ops = [s.op for s in v]
        dupes = sorted({o for o in ops if ops.count(o) > 1})
        if dupes:
            raise ValueError(f"steps repeat: {', '.join(dupes)}")
        return v


KIND_MODELS: dict[str, type[EntryBase]] = {
    "preset": Preset, "rubric": Rubric, "prompt": Prompt,
    "scenario": Scenario, "benchmark": Benchmark, "note": Note, "salvage_ladder": SalvageLadder,
}
MARKDOWN_BODY_KINDS = ("note", "prompt")  # kinds whose Markdown body becomes `text`

Entry = Preset | Rubric | Prompt | Scenario | Benchmark | Note | SalvageLadder
