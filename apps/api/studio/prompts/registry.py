# SPDX-License-Identifier: AGPL-3.0-or-later
"""Code-registered prompt keys.

Feature code declares a prompt it uses with

    @prompts.default("cards.shot", text="...", scenario="closeup", models=("flux",))
    def build_card(...): ...

or the same call without a decorated function. The text is authoring input only: `python -m studio.library
import-defaults` copies a new key into the library file as v1, `library check` fails when a registered key
has no library row, and `prompts.resolve()` never reads it.
"""
from __future__ import annotations

import dataclasses
import importlib
import re
from typing import Callable, Iterable, TypeVar

F = TypeVar("F", bound=Callable)
KEY = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclasses.dataclass(frozen=True)
class Default:
    key: str
    text: str
    title: str
    scenario: str | None
    models: tuple[str, ...]
    module: str

    @property
    def variables(self) -> list[str]:
        return sorted(set(PLACEHOLDER.findall(self.text)))


_defaults: dict[str, Default] = {}


def default(key: str, text: str, scenario: str | None = None, models: Iterable[str] = (), *,
            title: str | None = None, module: str | None = None) -> Callable[[F], F]:
    if not KEY.match(key):
        raise ValueError(f"prompt key {key!r} must be lower-case letters, digits, dots, dashes or underscores")
    d = Default(key, text, title or key, scenario, tuple(models), module or _caller_module())
    have = _defaults.get(key)
    if have and (have.text, have.scenario, have.models) != (d.text, d.scenario, d.models):
        raise ValueError(f"prompt key {key!r} is registered twice ({have.module} and {d.module})")
    _defaults[key] = d

    def wrap(fn: F) -> F:
        return fn
    return wrap


def _caller_module() -> str:
    import inspect
    frame = inspect.stack()[2]
    mod = inspect.getmodule(frame.frame)
    return mod.__name__ if mod else "?"


def registered() -> dict[str, Default]:
    return dict(_defaults)


def discover() -> dict[str, Default]:
    """Import the app (every router and job module) so every registration has run, then list them."""
    importlib.import_module("studio.main")
    importlib.import_module("studio.worker")
    return registered()


def unregister(key: str) -> None:
    """Tests only."""
    _defaults.pop(key, None)
