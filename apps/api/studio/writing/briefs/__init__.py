# SPDX-License-Identifier: AGPL-3.0-or-later
"""The briefs: the writing craft ported from prototype/server/briefs.py, one Markdown file per brief.

Each file starts with front matter (`id`, `version`) and may hold named parts after its main text,
each introduced by a line `-- <name> --`. Rendering is `str.format` only, so a literal brace in a
brief is written doubled (`{{`).
"""
from __future__ import annotations

import dataclasses
import functools
import pathlib
import re

DIR = pathlib.Path(__file__).resolve().parent
_PART = re.compile(r"^-- ([a-z_]+) --$", re.M)


@dataclasses.dataclass(frozen=True)
class Brief:
    id: str
    version: int
    parts: dict[str, str]

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def text(self, part: str = "main", **values) -> str:
        if part not in self.parts:
            raise KeyError(f"brief {self.id} has no part {part!r}")
        return self.parts[part].format(**values) if values else self.parts[part].format()


def parse(source: str, name: str = "?") -> Brief:
    m = re.match(r"\A---\n(.*?)\n---\n", source, re.S)
    if not m:
        raise ValueError(f"brief {name} has no front matter")
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    if "id" not in meta or "version" not in meta:
        raise ValueError(f"brief {name} front matter needs id and version")
    body = source[m.end():]
    pieces = _PART.split(body)
    parts = {"main": pieces[0].strip("\n")}
    for i in range(1, len(pieces), 2):
        parts[pieces[i]] = pieces[i + 1].strip("\n")
    return Brief(id=meta["id"], version=int(meta["version"]), parts=parts)


@functools.cache
def get(brief_id: str) -> Brief:
    path = DIR / f"{brief_id}.md"
    if not path.is_file():
        raise FileNotFoundError(f"no brief file {path}")
    brief = parse(path.read_text(), path.name)
    if brief.id != brief_id:
        raise ValueError(f"{path.name} declares id {brief.id!r}")
    return brief


def all_briefs() -> list[Brief]:
    return [get(p.stem) for p in sorted(DIR.glob("*.md"))]
