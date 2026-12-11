# SPDX-License-Identifier: AGPL-3.0-or-later
"""The craft index as plain rows, built only from pack files (no database here).

`build(root)` returns what the loader writes in one transaction: one `packs_installed` row per pack
(status ok or invalid, with the error) and the `pack_entries` rows of the valid packs only. An invalid
pack contributes no entries. `search_text` is the text the loader turns into the full-text vector.
"""
from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

from studio.packs.schema import EntryBase
from studio.packs.validator import LoadedEntry, PackReport, validate_all

BASE_FIELDS = ("id", "kind", "title", "sources", "tags")


@dataclasses.dataclass
class Index:
    packs: list[dict[str, Any]]
    entries: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {"packs": self.packs, "entries": self.entries}


def _flatten(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _flatten(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _flatten(v)]
    return []


def search_text(entry: EntryBase) -> str:
    body = entry.model_dump(mode="json", exclude=set(BASE_FIELDS))
    return "\n".join([entry.title, *entry.tags, *_flatten(body)])


def entry_row(report: PackReport, le: LoadedEntry) -> dict[str, Any]:
    e, m = le.entry, report.manifest
    assert m is not None
    return {
        "pack": m.name,
        "pack_version": m.version,
        "entry_id": e.id,
        "kind": e.kind,
        "title": e.title,
        "body": e.model_dump(mode="json", exclude=set(BASE_FIELDS)) | {"tags": list(e.tags)},
        "sources": [s.model_dump(mode="json", exclude_none=True) for s in e.sources],
        "licence": m.licence,
        "search_text": search_text(e),
        "file": le.file,
        "file_sha256": le.file_sha256,
    }


def pack_row(report: PackReport) -> dict[str, Any]:
    m = report.manifest
    return {
        "name": m.name if m else report.name,
        "version": m.version if m else None,
        "licence": m.licence if m else None,
        "path": str(report.path),
        "digest": report.digest,
        "status": "ok" if report.ok else "invalid",
        "error": "; ".join(str(i) for i in report.issues) or None,
        "entries": len(report.entries) if report.ok else 0,
    }


def build_from(reports: list[PackReport]) -> Index:
    return Index(packs=[pack_row(r) for r in reports],
                 entries=[entry_row(r, le) for r in reports if r.ok for le in r.entries])


def build(root: pathlib.Path) -> Index:
    return build_from(validate_all(pathlib.Path(root)))
