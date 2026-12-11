# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maintainer operations on the two committed files: `library/library.sqlite` and its text twin
`library/library.sql`. The running app never calls these; it only reads (see `loader`).
"""
from __future__ import annotations

import os
import pathlib

from studio.config import REPO_ROOT
from studio.library import sqltext, store
from studio.library.schema import Rows


def library_dir() -> pathlib.Path:
    env = os.environ.get("STUDIO_LIBRARY_PATH")
    return pathlib.Path(env).parent if env else REPO_ROOT / "library"


def sqlite_path(directory: pathlib.Path | None = None) -> pathlib.Path:
    return (directory or library_dir()) / "library.sqlite"


def sql_path(directory: pathlib.Path | None = None) -> pathlib.Path:
    return (directory or library_dir()) / "library.sql"


def dump_text(path: pathlib.Path) -> str:
    """The canonical text of a library file."""
    return sqltext.render(store.read(path))


def save(rows: Rows, directory: pathlib.Path | None = None) -> None:
    """Write both files from `rows`: the text twin and a freshly built binary."""
    rows = with_meta(rows)
    text = sqltext.render(rows)
    store.write(sqltext.parse(text), sqlite_path(directory))
    sql_path(directory).write_text(text, encoding="utf-8")


def build(directory: pathlib.Path | None = None, *, force: bool = False) -> bool:
    """Rebuild the binary from the text twin. Leaves an existing file alone (same bytes in git) when it
    already holds exactly those rows, unless `force`. Returns True when it wrote the file."""
    text = sql_path(directory).read_text(encoding="utf-8")
    rows = sqltext.parse(text)
    target = sqlite_path(directory)
    if not force and target.exists():
        try:
            if sqltext.render(store.read(target)) == sqltext.render(rows):
                return False
        except Exception:  # unreadable or wrong layout: rebuild it
            pass
    store.write(rows, target)
    return True


def dump(directory: pathlib.Path | None = None) -> str:
    """Rewrite the text twin from the binary; returns the text."""
    text = dump_text(sqlite_path(directory))
    sql_path(directory).write_text(text, encoding="utf-8")
    return text


def with_meta(rows: Rows) -> Rows:
    from studio.library.schema import SCHEMA_VERSION
    meta = {r["key"]: r for r in rows["meta"]}
    meta["schema_version"] = {"key": "schema_version", "value": SCHEMA_VERSION}
    return {**rows, "meta": list(meta.values())}


def load_rows(directory: pathlib.Path | None = None) -> Rows:
    """The rows a writer starts from: the binary when present, else the text twin, else empty."""
    from studio.library.schema import empty
    if sqlite_path(directory).exists():
        return store.read(sqlite_path(directory))
    if sql_path(directory).exists():
        return sqltext.parse(sql_path(directory).read_text(encoding="utf-8"))
    return empty()
