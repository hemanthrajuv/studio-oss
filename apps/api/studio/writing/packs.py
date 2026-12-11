# SPDX-License-Identifier: AGPL-3.0-or-later
"""Minimal reader for the two starter packs the writing stages need (`story-rubric`, `story-craft`).

The general pack loader and craft index come with learning-loop (content-packs); until then this reads
the same layout: `packs/<id>/pack.yaml` (id, version, licence, files, sources) plus the files it lists.
`check()` runs at start-up and fails with the missing path when a required file is absent.
"""
from __future__ import annotations

import dataclasses
import functools
import os
import pathlib
import re

import yaml

from studio.config import REPO_ROOT

REQUIRED = {"story-rubric": ["pack.yaml", "rubric.yaml"],
            "story-craft": ["pack.yaml", "premise.md", "script.md", "critique.md"]}
CRAFT_STAGES = ("premise", "script", "critique")


class PackError(RuntimeError):
    pass


def root() -> pathlib.Path:
    return pathlib.Path(os.environ.get("STUDIO_PACKS_ROOT") or REPO_ROOT / "packs")


@dataclasses.dataclass(frozen=True)
class Criterion:
    id: str
    name: str
    question: str
    guidance: str
    weight: float


@dataclasses.dataclass(frozen=True)
class Rubric:
    id: str
    version: int
    pass_mark: float
    criteria: tuple[Criterion, ...]

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def text(self) -> str:
        """The rubric as the story-stage checks every premise, script and critique prompt carries."""
        lines = [f"Story rubric {self.ref} — each criterion scored 0 to 1; pass mark {self.pass_mark:.2f}."]
        for c in self.criteria:
            lines.append(f"\n- {c.name} [{c.id}, weight {c.weight:g}]: {c.question}\n  {c.guidance.strip()}")
        return "\n".join(lines)


def _yaml(path: pathlib.Path) -> dict:
    if not path.is_file():
        raise PackError(f"pack file missing: {path}")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise PackError(f"pack file is not valid YAML: {path}: {e}") from e
    if not isinstance(data, dict):
        raise PackError(f"pack file must be a mapping: {path}")
    return data


def _meta(pack_id: str, base: pathlib.Path) -> dict:
    meta = _yaml(base / pack_id / "pack.yaml")
    for key in ("id", "version", "licence", "sources"):
        if not meta.get(key):
            raise PackError(f"{base / pack_id / 'pack.yaml'}: missing {key}")
    if meta["id"] != pack_id:
        raise PackError(f"{base / pack_id / 'pack.yaml'}: id is {meta['id']!r}, expected {pack_id!r}")
    return meta


def load_rubric(base: pathlib.Path | None = None) -> Rubric:
    base = base or root()
    meta = _meta("story-rubric", base)
    path = base / "story-rubric" / "rubric.yaml"
    data = _yaml(path)
    try:
        criteria = tuple(Criterion(id=str(c["id"]), name=str(c["name"]), question=str(c["question"]),
                                   guidance=str(c.get("guidance") or ""), weight=float(c.get("weight", 1)))
                         for c in data["criteria"])
        pass_mark = float(data["pass_mark"])
    except (KeyError, TypeError, ValueError) as e:
        raise PackError(f"{path}: needs pass_mark and criteria with id, name, question ({e})") from e
    if not criteria or len({c.id for c in criteria}) != len(criteria):
        raise PackError(f"{path}: criteria must be present and their ids unique")
    if not 0 < pass_mark <= 1:
        raise PackError(f"{path}: pass_mark must be between 0 and 1")
    return Rubric(id=meta["id"], version=int(meta["version"]), pass_mark=pass_mark, criteria=criteria)


def load_craft(base: pathlib.Path | None = None) -> dict[str, list[tuple[str, str]]]:
    """stage → [(name, text)] craft notes, front matter stripped."""
    base = base or root()
    meta = _meta("story-craft", base)
    out: dict[str, list[tuple[str, str]]] = {}
    for stage in CRAFT_STAGES:
        path = base / "story-craft" / f"{stage}.md"
        if not path.is_file():
            raise PackError(f"pack file missing: {path}")
        text = re.sub(r"\A---.*?---\s*", "", path.read_text(), flags=re.S).strip()
        out[stage] = [(f"{meta['id']}@{meta['version']} — {stage}", text)]
    return out


def check(base: pathlib.Path | None = None) -> None:
    """Start-up check: every required pack file exists and parses."""
    base = base or root()
    for pack_id, files in REQUIRED.items():
        for name in files:
            if not (base / pack_id / name).is_file():
                raise PackError(f"pack file missing: {base / pack_id / name}")
    load_rubric(base)
    load_craft(base)


@functools.cache
def rubric() -> Rubric:
    return load_rubric()


@functools.cache
def craft() -> dict[str, list[tuple[str, str]]]:
    return load_craft()
