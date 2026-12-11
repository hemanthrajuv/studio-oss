# SPDX-License-Identifier: AGPL-3.0-or-later
"""Licence and source audit over pack files, independent of the format validator.

Reads the raw YAML and Markdown front matter (not the Pydantic models), so a bug in the schema cannot
hide an entry without a source. Checks: every pack declares the expected licence; every entry has at
least one source with a title; with `require_urls`, at least one of its sources has an http(s) link.
"""
from __future__ import annotations

import pathlib
import re

import yaml

from studio.packs.validator import ENTRY_SUFFIXES, FRONT_MATTER, pack_dirs


def _entries(pack: pathlib.Path, manifest: dict) -> list[tuple[str, dict]]:
    files = manifest.get("files")
    if isinstance(files, list):
        paths = [pack / f for f in files]
    else:
        paths = sorted(p for p in (pack / "entries").rglob("*") if p.suffix in ENTRY_SUFFIXES)
    out = []
    for p in paths:
        rel = p.relative_to(pack).as_posix()
        if not p.is_file():
            out.append((rel, {}))
            continue
        text = p.read_text()
        if p.suffix == ".md":
            m = FRONT_MATTER.match(text)
            data = yaml.safe_load(m.group(1)) if m else {}
        else:
            data = yaml.safe_load(text)
        items = data["entries"] if isinstance(data, dict) and "entries" in data and "kind" not in data else [data]
        out += [(rel, item if isinstance(item, dict) else {}) for item in items]
    return out


def _source_problems(sources: object, require_urls: bool) -> list[str]:
    if not isinstance(sources, list) or not sources:
        return ["no source"]
    problems, linked = [], False
    for s in sources:
        title = s if isinstance(s, str) else (s.get("title") if isinstance(s, dict) else None)
        url = s.get("url") if isinstance(s, dict) else None
        if not title or not str(title).strip():
            problems.append("a source without a title")
        linked = linked or (isinstance(url, str) and re.match(r"https?://\S+$", url) is not None)
    if require_urls and not linked:
        problems.append("no source with a link")
    return problems


def audit(root: pathlib.Path, *, licence: str = "CC-BY-4.0", require_urls: bool = False,
          only: set[str] | None = None) -> tuple[list[str], int]:
    """(problems, entries checked) over every pack under root (or only the packs named in `only`)."""
    problems: list[str] = []
    checked = 0
    for pack in pack_dirs(pathlib.Path(root)):
        if only is not None and pack.name not in only:
            continue
        try:
            manifest = yaml.safe_load((pack / "pack.yaml").read_text()) or {}
        except (OSError, yaml.YAMLError) as e:
            problems.append(f"{pack.name}: pack.yaml unreadable ({e})")
            continue
        if manifest.get("licence") != licence:
            problems.append(f"{pack.name}: licence is {manifest.get('licence')!r}, expected {licence!r}")
        for rel, entry in _entries(pack, manifest):
            checked += 1
            for p in _source_problems(entry.get("sources"), require_urls):
                problems.append(f"{pack.name}/{rel}: entry {entry.get('id')!r}: {p}")
    return problems, checked
