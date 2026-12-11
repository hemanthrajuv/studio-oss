# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a repository pack contributes to the library: its prompt and rubric entries, in the library's form.

A prompt entry's key is its `key`; a rubric entry's key is its entry `id` (the key review and auto-checks
use). Comparison is on the stored text: prompt text and variables; rubric criteria and pass threshold.
"""
from __future__ import annotations

import dataclasses
import pathlib

from studio.library.schema import jtext
from studio.packs.schema import Prompt as PromptEntry
from studio.packs.schema import Rubric as RubricEntry
from studio.packs.validator import validate_all


@dataclasses.dataclass(frozen=True)
class PackPrompt:
    pack: str
    pack_version: str
    entry_id: str
    key: str
    title: str
    scenario: str | None
    model_families: tuple[str, ...]
    text: str
    variables: str  # JSON text as stored

    @property
    def ref(self) -> str:
        return f"{self.pack}@{self.pack_version}:{self.entry_id}"


@dataclasses.dataclass(frozen=True)
class PackRubric:
    pack: str
    pack_version: str
    entry_id: str
    key: str
    title: str
    applies_to: tuple[str, ...]
    criteria: str  # JSON text as stored
    pass_threshold: float

    @property
    def ref(self) -> str:
        return f"{self.pack}@{self.pack_version}:{self.entry_id}"


def criteria_text(entry: RubricEntry) -> str:
    return jtext([c.model_dump(mode="json", exclude_none=True) for c in entry.criteria])


def collect(root: pathlib.Path) -> tuple[list[PackPrompt], list[PackRubric]]:
    """Prompt and rubric entries of every valid pack under `root` (invalid packs fail the pack tests)."""
    prompts: list[PackPrompt] = []
    rubrics: list[PackRubric] = []
    for report in validate_all(pathlib.Path(root)):
        if not report.ok:
            continue
        m = report.manifest
        for le in report.entries:
            e = le.entry
            if isinstance(e, PromptEntry):
                prompts.append(PackPrompt(m.name, m.version, e.id, e.key, e.title, e.scenario,
                                          tuple(e.model_families), e.text, jtext(list(e.variables))))
            elif isinstance(e, RubricEntry):
                rubrics.append(PackRubric(m.name, m.version, e.id, e.id, e.title, tuple(e.applies_to),
                                          criteria_text(e), float(e.pass_threshold)))
    return prompts, rubrics
