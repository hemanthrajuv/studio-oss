# SPDX-License-Identifier: AGPL-3.0-or-later
"""The library as the running app sees it: read once from the file (read-only), kept in memory, and read
again only when the file's digest changes.

    lib = current()                       # STUDIO_LIBRARY_PATH or <repo>/library/library.sqlite
    v = lib.live_prompt_version("keyframe.still")
    lib.prompt_version(version_id)        # any version by its uuid, or None

Texts in the library are data: callers put them into prompts, never execute them.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import pathlib
import threading
from typing import Any

from studio.config import REPO_ROOT
from studio.library import store
from studio.library.schema import Rows


class LibraryKeyMissing(KeyError):
    """A key the code asks for has no row in the library file."""

    def __str__(self) -> str:  # KeyError would quote the message
        return str(self.args[0]) if self.args else "library key missing"


def default_path() -> pathlib.Path:
    return pathlib.Path(os.environ.get("STUDIO_LIBRARY_PATH") or REPO_ROOT / "library" / "library.sqlite")


def _split_trust(variables):
    from studio.prompts.trust import split  # bare names or {name, trust} objects (agent-security 2.2)
    return split(variables)


def _j(text: str | None, default: Any) -> Any:
    return default if text is None else json.loads(text)


@dataclasses.dataclass(frozen=True)
class Prompt:
    key: str
    title: str
    scenario_key: str | None
    model_families: tuple[str, ...]
    source_entry_id: str | None


@dataclasses.dataclass(frozen=True)
class PromptVersion:
    id: str
    prompt_key: str
    number: int
    text: str
    variables: tuple[str, ...]
    status: str
    why: str
    source: str
    source_ref: str | None
    evidence: dict | None
    created_at: str
    created_by: str
    trust: tuple[tuple[str, str], ...] = ()   # (name, trusted|untrusted) for each declared variable

    @property
    def label(self) -> str:
        return str(self.number)


@dataclasses.dataclass(frozen=True)
class Rubric:
    key: str
    title: str
    applies_to: tuple[str, ...]
    source_entry_id: str | None


@dataclasses.dataclass(frozen=True)
class RubricVersion:
    id: str
    rubric_key: str
    number: int
    criteria: tuple[dict, ...]
    pass_threshold: float
    status: str
    why: str
    source: str
    source_ref: str | None
    evidence: dict | None
    created_at: str
    created_by: str

    @property
    def label(self) -> str:
        return str(self.number)


@dataclasses.dataclass(frozen=True)
class EvalSet:
    key: str
    title: str
    prompt_key: str | None
    rubric_key: str | None
    description: str | None


@dataclasses.dataclass(frozen=True)
class EvalCase:
    id: str
    set_key: str
    number: int
    inputs: dict
    expected_verdict: str | None
    media: tuple[str, ...]
    note: str | None
    created_at: str


@dataclasses.dataclass(frozen=True)
class EvalBaseline:
    id: str
    set_key: str
    prompt_version_id: str
    rubric_version_id: str
    judge_key: str
    mean: float
    passed: int
    cases: int
    per_case: dict
    tolerance: float
    recorded_at: str
    recorded_by: str


@dataclasses.dataclass(frozen=True)
class Judge:
    key: str
    judge_model: str
    judge_prompt_version: str
    rubric_version_id: str
    calibration: dict | None
    created_at: str


class Library:
    def __init__(self, rows: Rows, *, path: pathlib.Path | None = None, digest: str = ""):
        self.path, self.digest = path, digest
        self.meta = {r["key"]: r["value"] for r in rows["meta"]}
        self.prompts = {r["key"]: Prompt(r["key"], r["title"], r["scenario_key"],
                                         tuple(_j(r["model_families"], [])), r["source_entry_id"])
                        for r in rows["prompts"]}
        self.prompt_versions: dict[str, list[PromptVersion]] = {k: [] for k in self.prompts}
        self._pv: dict[str, PromptVersion] = {}
        for r in rows["prompt_versions"]:
            names, trust = _split_trust(_j(r["variables"], []))
            v = PromptVersion(**{**r, "variables": names, "trust": tuple(sorted(trust.items())),
                                 "evidence": _j(r["evidence"], None)})
            self.prompt_versions.setdefault(v.prompt_key, []).append(v)
            self._pv[v.id] = v
        self.rubrics = {r["key"]: Rubric(r["key"], r["title"], tuple(_j(r["applies_to"], [])),
                                         r["source_entry_id"]) for r in rows["rubrics"]}
        self.rubric_versions: dict[str, list[RubricVersion]] = {k: [] for k in self.rubrics}
        self._rv: dict[str, RubricVersion] = {}
        for r in rows["rubric_versions"]:
            v = RubricVersion(**{**r, "criteria": tuple(_j(r["criteria"], [])),
                                 "pass_threshold": float(r["pass_threshold"]),
                                 "evidence": _j(r["evidence"], None)})
            self.rubric_versions.setdefault(v.rubric_key, []).append(v)
            self._rv[v.id] = v
        self.eval_sets = {r["key"]: EvalSet(**r) for r in rows["eval_sets"]}
        self.eval_cases: dict[str, list[EvalCase]] = {k: [] for k in self.eval_sets}
        for r in rows["eval_cases"]:
            c = EvalCase(**{**r, "inputs": _j(r["inputs"], {}), "media": tuple(_j(r["media"], []))})
            self.eval_cases.setdefault(c.set_key, []).append(c)
        self.eval_baselines: list[EvalBaseline] = sorted(
            (EvalBaseline(**{**r, "per_case": _j(r["per_case"], {}), "mean": float(r["mean"]),
                             "tolerance": float(r["tolerance"])}) for r in rows.get("eval_baselines", [])),
            key=lambda b: (b.set_key, b.recorded_at, b.id))
        self.judges: dict[str, Judge] = {r["key"]: Judge(**{**r, "calibration": _j(r["calibration"], None)})
                                         for r in rows.get("judges", [])}
        for vs in (*self.prompt_versions.values(), *self.rubric_versions.values()):
            vs.sort(key=lambda v: v.number)
        for cs in self.eval_cases.values():
            cs.sort(key=lambda c: c.number)

    # prompts
    def prompt(self, key: str) -> Prompt:
        try:
            return self.prompts[key]
        except KeyError:
            raise LibraryKeyMissing(f"prompt {key!r} is not in the library file ({self.path}); "
                                    f"run `python -m studio.library import-defaults`") from None

    def versions(self, key: str) -> list[PromptVersion]:
        self.prompt(key)
        return list(self.prompt_versions.get(key, []))

    def live_prompt_version(self, key: str) -> PromptVersion:
        live = [v for v in self.versions(key) if v.status == "live"]
        if not live:
            raise LibraryKeyMissing(f"prompt {key!r} has no live version in the library file")
        return live[-1]

    def prompt_version(self, version_id: str) -> PromptVersion | None:
        return self._pv.get(str(version_id))

    # rubrics
    def rubric(self, key: str) -> Rubric:
        try:
            return self.rubrics[key]
        except KeyError:
            raise LibraryKeyMissing(f"rubric {key!r} is not in the library file ({self.path})") from None

    def rubric_versions_of(self, key: str) -> list[RubricVersion]:
        self.rubric(key)
        return list(self.rubric_versions.get(key, []))

    def live_rubric_version(self, key: str) -> RubricVersion:
        live = [v for v in self.rubric_versions_of(key) if v.status == "live"]
        if not live:
            raise LibraryKeyMissing(f"rubric {key!r} has no live version in the library file")
        return live[-1]

    def rubric_version(self, version_id: str) -> RubricVersion | None:
        return self._rv.get(str(version_id))

    # evals-and-arena
    def baseline(self, set_key: str, prompt_version_id: str) -> EvalBaseline | None:
        """The newest baseline recorded for a set on a prompt version."""
        rows = [b for b in self.eval_baselines if b.set_key == set_key and b.prompt_version_id == str(prompt_version_id)]
        return rows[-1] if rows else None

    def judge_for(self, judge_model: str, judge_prompt_version: str, rubric_version_id: str) -> Judge | None:
        return next((j for j in self.judges.values() if (j.judge_model, j.judge_prompt_version, j.rubric_version_id)
                     == (judge_model, judge_prompt_version, str(rubric_version_id))), None)


_lock = threading.Lock()
_cache: dict[pathlib.Path, tuple[tuple[int, int], str, Library]] = {}


def file_digest(path: pathlib.Path) -> str:
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def load(path: pathlib.Path | str | None = None) -> Library:
    """The library at `path`, from memory unless the file changed (size/mtime, then sha256)."""
    p = pathlib.Path(path or default_path()).resolve()
    st = p.stat()
    stamp = (st.st_size, st.st_mtime_ns)
    with _lock:
        hit = _cache.get(p)
        if hit and hit[0] == stamp:
            return hit[2]
        digest = file_digest(p)
        if hit and hit[1] == digest:
            _cache[p] = (stamp, digest, hit[2])
            return hit[2]
        lib = Library(store.read(p), path=p, digest=digest)
        _cache[p] = (stamp, digest, lib)
        return lib


def current() -> Library:
    return load(default_path())


def clear_cache() -> None:
    with _lock:
        _cache.clear()
