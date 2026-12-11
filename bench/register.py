# SPDX-License-Identifier: AGPL-3.0-or-later
"""The benchmark register (bench/register.yaml): what each benchmark is and when someone verified it."""
from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

import yaml

DEFAULT = pathlib.Path(__file__).resolve().parent / "register.yaml"
REQUIRED = ("name", "version", "source_url", "licence", "scorer")


class RegisterError(ValueError):
    """The register is malformed, or the benchmark is missing from it."""


class Unchecked(RegisterError):
    """The benchmark's entry has not been verified, so it may not run."""


@dataclasses.dataclass(frozen=True)
class Entry:
    key: str
    name: str
    version: str
    source_url: str
    licence: str
    scorer: str
    kind: str
    adapter: str | None
    checked_on: str | None
    checked_by: str | None
    extra: dict[str, Any]

    @property
    def checked(self) -> bool:
        return bool(self.checked_on) and bool(self.checked_by)

    def row(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "version": self.version, "source_url": self.source_url,
                "licence": self.licence, "scorer": self.scorer, "checked_on": self.checked_on,
                "checked_by": self.checked_by}


def load(path: pathlib.Path | None = None) -> dict[str, Entry]:
    path = path or DEFAULT
    data = yaml.safe_load(path.read_text()) or {}
    out: dict[str, Entry] = {}
    for key, raw in (data.get("benchmarks") or {}).items():
        if not isinstance(raw, dict):
            raise RegisterError(f"{path}: entry {key!r} is not a mapping")
        missing = [f for f in REQUIRED if not str(raw.get(f) or "").strip()]
        if missing:
            raise RegisterError(f"{path}: entry {key!r} lacks {', '.join(missing)}")
        known = set(REQUIRED) | {"kind", "adapter", "checked_on", "checked_by"}
        out[key] = Entry(key=key, **{f: str(raw[f]).strip() for f in REQUIRED},
                         kind=str(raw.get("kind") or "image"), adapter=raw.get("adapter") or None,
                         checked_on=str(raw["checked_on"]).strip() if raw.get("checked_on") else None,
                         checked_by=str(raw["checked_by"]).strip() if raw.get("checked_by") else None,
                         extra={k: v for k, v in raw.items() if k not in known})
    return out


def require(key: str, path: pathlib.Path | None = None) -> Entry:
    """The entry for a run: refused when it is missing or unchecked."""
    entries = load(path)
    if key not in entries:
        raise RegisterError(f"{key!r} is not in the benchmark register ({path or DEFAULT}); add an entry "
                            "with its name, version, source, licence and scorer first")
    e = entries[key]
    if not e.checked:
        raise Unchecked(f"{key!r} is not checked: verify its name, version and licence (data, scorer code and "
                        f"weights) against {e.source_url}, then set checked_on and checked_by in "
                        f"{path or DEFAULT}. Nothing was run.")
    return e
