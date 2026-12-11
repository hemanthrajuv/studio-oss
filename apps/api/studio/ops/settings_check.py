# SPDX-License-Identifier: AGPL-3.0-or-later
"""Required settings, from studio/upgrade.yaml. In production the API and workers refuse to start while any
is missing, and the message names every missing one (not just the first)."""
from __future__ import annotations

import dataclasses
import functools
import os
import pathlib
from collections.abc import Mapping

import yaml

MANIFEST = pathlib.Path(__file__).resolve().parents[1] / "upgrade.yaml"


@dataclasses.dataclass(frozen=True)
class Requirement:
    name: str
    release: str
    notes: str
    help: str = ""
    alternatives: tuple[str, ...] = ()
    when: tuple[tuple[str, str], ...] = ()

    def applies(self, env: Mapping[str, str]) -> bool:
        return all((env.get(k) or "").lower() == v.lower() for k, v in self.when)

    def satisfied(self, env: Mapping[str, str]) -> bool:
        return any((env.get(n) or "").strip() for n in (self.name, *self.alternatives))

    def describe(self) -> str:
        alt = f" (or {', '.join(self.alternatives)})" if self.alternatives else ""
        return f"{self.name}{alt}: {self.help}" if self.help else f"{self.name}{alt}"


@functools.lru_cache
def manifest() -> dict:
    return yaml.safe_load(MANIFEST.read_text())


def requirements() -> list[Requirement]:
    out = []
    for rel in manifest()["releases"]:
        for r in rel.get("required", []):
            out.append(Requirement(name=r["name"], release=str(rel["version"]), notes=rel.get("notes", ""),
                                   help=r.get("help", ""), alternatives=tuple(r.get("alternatives", [])),
                                   when=tuple((r.get("when") or {}).items())))
    return out


def missing(env: Mapping[str, str]) -> list[Requirement]:
    return [r for r in requirements() if r.applies(env) and not r.satisfied(env)]


def read_dotenv(path: pathlib.Path) -> dict[str, str]:
    """A .env file's values, parsed the way pydantic-settings reads them (python-dotenv)."""
    from dotenv import dotenv_values
    return {k.upper(): v or "" for k, v in dotenv_values(path).items()}


def environment(dotenv: pathlib.Path | None = None) -> dict[str, str]:
    """The process environment over the values of a .env file, as Settings sees them."""
    env = read_dotenv(dotenv) if dotenv and dotenv.exists() else {}
    env.update({k.upper(): v for k, v in os.environ.items()})
    return env


class MissingSettings(RuntimeError):
    def __init__(self, items: list[Requirement]):
        self.items = items
        lines = "\n".join(f"  - {r.describe()}" for r in items)
        super().__init__(f"Studio can't start: {len(items)} required setting(s) missing:\n{lines}\n"
                         f"See UPGRADING.md and docs/self-hosting/settings.md.")


def check(dotenv: pathlib.Path | None = None) -> None:
    """Raise MissingSettings naming every missing required setting."""
    if items := missing(environment(dotenv)):
        raise MissingSettings(items)
