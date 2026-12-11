# SPDX-License-Identifier: AGPL-3.0-or-later
"""Registries later changes use to plug a stage kind's content into gates and the desk.

A change that owns a stage kind registers, at import time:

    from studio.projects import registry

    @registry.gate_requirement("premise")
    def premise_ready(db, project) -> list[str]:
        return [] if approved_premise(db, project.id) else ["The premise needs an approved version."]

    @registry.gate_snapshot("premise")      # what a gate pass approves (stored on the pass)
    def premise_snapshot(db, project) -> dict[str, int]:
        return {f"premise:{p.id}": p.approved_version}

    @registry.current_versions("premise")   # what is approved now; differs from the pass → needs a look
    def premise_now(db, project) -> dict[str, int]: ...

    @registry.next_steps("premise")
    def premise_steps(db, project, principal) -> list[registry.Step]: ...

    @registry.stage_items("premise")        # work held by the stage, named when removal is refused
    def premise_items(db, project) -> list[str]:
        return ["3 premise versions"] if count else []

Several functions may be registered for one kind; their results are concatenated (requirements, steps)
or merged (snapshots, versions). Item refs are strings `"<item_type>:<id>"`; versions are ints or strings.
"""
from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Callable, Iterator
from typing import Any

from studio.projects.kinds import is_kind

RequirementFn = Callable[[Any, Any], list[str]]
VersionsFn = Callable[[Any, Any], dict[str, Any]]
StepsFn = Callable[[Any, Any, Any], list["Step"]]


@dataclasses.dataclass(frozen=True)
class Step:
    """A next step for the desk: what to do, where to do it, and what kind of step it is."""
    text: str
    link: str | None = None
    kind: str = "feature"


_REQUIREMENTS: dict[str, list[RequirementFn]] = {}
_SNAPSHOTS: dict[str, list[VersionsFn]] = {}
_CURRENT: dict[str, list[VersionsFn]] = {}
_STEPS: dict[str, list[StepsFn]] = {}
_ITEMS: dict[str, list[RequirementFn]] = {}
_LOCKED: set[str] = set()  # kinds whose requirements were replaced (e2e fakes); later adds are ignored


def _register(table: dict[str, list], kind: str, fn: Callable | None):
    if not is_kind(kind):
        raise ValueError(f"unknown stage kind {kind!r}")

    def add(f: Callable) -> Callable:
        table.setdefault(kind, []).append(f)
        return f

    return add(fn) if fn is not None else add


def gate_requirement(kind: str, fn: RequirementFn | None = None):
    """Register `fn(db, project) -> list[str]`: unmet requirements of the kind's gate (empty = met)."""
    if kind in _LOCKED:  # replaced by the e2e fakes: keep the function, do not register it
        return fn if fn is not None else (lambda f: f)
    return _register(_REQUIREMENTS, kind, fn)


def gate_snapshot(kind: str, fn: VersionsFn | None = None):
    """Register `fn(db, project) -> {item_ref: version}`: the versions a pass of this gate approves."""
    return _register(_SNAPSHOTS, kind, fn)


def current_versions(kind: str, fn: VersionsFn | None = None):
    """Register `fn(db, project) -> {item_ref: version}`: the versions approved now."""
    return _register(_CURRENT, kind, fn)


def next_steps(kind: str, fn: StepsFn | None = None):
    """Register `fn(db, project, principal) -> list[Step]`: feature next steps while this stage is current."""
    return _register(_STEPS, kind, fn)


def stage_items(kind: str, fn: RequirementFn | None = None):
    """Register `fn(db, project) -> list[str]`: the work a stage of this kind holds, in words
    ("2 premise versions"); a stage holding work is not removed without moving its tasks."""
    return _register(_ITEMS, kind, fn)


def items_in(db, project, kind: str) -> list[str]:
    return [msg for f in _ITEMS.get(kind, []) for msg in f(db, project)]


def replace_requirements(kind: str, fns: list[RequirementFn]) -> None:
    """Replace every gate requirement of a kind, now and for later registrations (the e2e fakes only)."""
    _register(_REQUIREMENTS, kind, None)  # validates the kind
    _REQUIREMENTS[kind] = list(fns)
    _LOCKED.add(kind)


def unmet(db, project, kind: str) -> list[str]:
    return [msg for f in _REQUIREMENTS.get(kind, []) for msg in f(db, project)]


def snapshot(db, project, kind: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in _SNAPSHOTS.get(kind, []):
        out.update(f(db, project))
    return out


def current(db, project, kind: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in _CURRENT.get(kind, _SNAPSHOTS.get(kind, [])):
        out.update(f(db, project))
    return out


def has_versions(kind: str) -> bool:
    return bool(_SNAPSHOTS.get(kind) or _CURRENT.get(kind))


def steps(db, project, kind: str, principal) -> list[Step]:
    return [s for f in _STEPS.get(kind, []) for s in f(db, project, principal)]


def changed(approved: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """Item refs a pass approved whose approved version is no longer the same (needs a look)."""
    return [ref for ref, version in approved.items() if now.get(ref) != version]


@contextlib.contextmanager
def isolated(*empty: str) -> Iterator[None]:
    """Tests: register freely inside the block; every registry is restored afterwards. Kinds named in
    `empty` start the block with nothing registered (features' real functions set aside)."""
    tables = (_REQUIREMENTS, _SNAPSHOTS, _CURRENT, _STEPS, _ITEMS)
    saved = [(t, {k: list(v) for k, v in t.items()}) for t in tables]
    locked = set(_LOCKED)
    for kind in empty:
        for t in tables:
            t.pop(kind, None)
        _LOCKED.discard(kind)
    try:
        yield
    finally:
        for table, copy in saved:
            table.clear()
            table.update(copy)
        _LOCKED.clear()
        _LOCKED.update(locked)
