# SPDX-License-Identifier: AGPL-3.0-or-later
"""Opening, reading and writing the library file.

`connect_readonly(path)` is the only way the app opens the file: an SQLite URI with `mode=ro&immutable=1`
and an authorizer that permits reads only, so neither a bug nor a crafted file can make Studio write it or
reach another database. `write(rows, path)` is for the maintainer commands (build, imports, publish): it
builds a fresh file next to the target from the tool's own schema, binds every value as a parameter,
vacuums, and swaps it in.
"""
from __future__ import annotations

import os
import pathlib
import sqlite3
import tempfile
import urllib.parse

from studio.library.schema import TABLES, USER_VERSION, Rows, empty, sort_rows

_READ_PRAGMAS = {"user_version", "freelist_count", "integrity_check", "page_count", "table_info"}


def _authorize(action, arg1, arg2, _db, _trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and arg1 in _READ_PRAGMAS and arg2 is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def uri(path: pathlib.Path | str) -> str:
    p = pathlib.Path(path).resolve()
    return "file:" + urllib.parse.quote(str(p)) + "?mode=ro&immutable=1"


def connect_readonly(path: pathlib.Path | str) -> sqlite3.Connection:
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"library file not found: {p}")
    conn = sqlite3.connect(uri(p), uri=True)
    conn.set_authorizer(_authorize)
    return conn


def read(path: pathlib.Path | str) -> Rows:
    """Every row of the file, in canonical order, with raw SQL values (JSON columns stay text)."""
    conn = connect_readonly(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != USER_VERSION:
            raise ValueError(f"{path}: library user_version is {version}, this Studio reads {USER_VERSION}")
        rows = empty()
        for t in TABLES:
            cur = conn.execute(f"SELECT {', '.join(t.columns)} FROM {t.name}")
            rows[t.name] = [dict(zip(t.columns, r)) for r in cur.fetchall()]
        return sort_rows(rows)
    finally:
        conn.close()


def write(rows: Rows, path: pathlib.Path | str) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".library-", suffix=".sqlite", dir=path.parent)
    os.close(fd)
    os.unlink(tmp)
    try:
        conn = sqlite3.connect(tmp, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute(f"PRAGMA user_version={USER_VERSION}")
            conn.execute("BEGIN")
            for t in TABLES:
                conn.execute(t.ddl)
            for t in TABLES:
                marks = ",".join("?" for _ in t.columns)
                conn.executemany(f"INSERT INTO {t.name}({','.join(t.columns)}) VALUES({marks})",
                                 [tuple(r.get(c) for c in t.columns) for r in sort_rows(rows)[t.name]])
            conn.execute("COMMIT")
            conn.execute("VACUUM")
        finally:
            conn.close()
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
