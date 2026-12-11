# SPDX-License-Identifier: AGPL-3.0-or-later
"""`library/library.sql`, the library file's canonical text twin: what reviewers read and where merge
conflicts are resolved.

`render(rows)` writes it: a header, `PRAGMA user_version`, the tool's own CREATE TABLE statements, then one
INSERT per row, tables in a fixed order and rows sorted by key and number.

`parse(text)` reads it back without executing it. The text is a repository file anyone can edit, so it is
treated as untrusted data: the CREATE statements must equal the tool's own, and each INSERT is tokenised
here into literal values (strings, numbers, NULL) that are later bound as parameters. Any other statement,
an unknown table or column, or an expression in place of a literal is refused with its line number.
"""
from __future__ import annotations

import math
import re
from typing import Any

from studio.library.schema import ADDED_IN, BY_NAME, TABLES, USER_VERSION, Rows, empty, sort_rows

HEADER = (
    "-- Studio shipped library: the text twin of library/library.sqlite.\n"
    "-- Written by `python -m studio.library` (dump, import-packs, import-defaults, publish). Review this file,\n"
    "-- not the binary. Rows are append-only: only `status` may change. After resolving a merge conflict here,\n"
    "-- run `python -m studio.library build` to rewrite the .sqlite file, then `check`.\n"
)


class SqlTextError(ValueError):
    pass


def literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SqlTextError(f"cannot store {value!r} in the library")
        text = repr(value)
        return text if any(ch in text for ch in ".e") else text + ".0"
    if isinstance(value, str):
        if "\x00" in value:
            raise SqlTextError("text holds a NUL character")
        return "'" + value.replace("'", "''") + "'"
    raise SqlTextError(f"cannot store a {type(value).__name__} in the library")


def render(rows: Rows) -> str:
    rows = sort_rows(rows)
    out = [HEADER, f"PRAGMA user_version={USER_VERSION};\n"]
    for t in TABLES:
        out.append(t.ddl + ";\n")
    for t in TABLES:
        if not rows[t.name]:
            continue
        out.append("\n")
        cols = ",".join(t.columns)
        for r in rows[t.name]:
            vals = ",".join(literal(r.get(c)) for c in t.columns)
            out.append(f"INSERT INTO {t.name}({cols}) VALUES({vals});\n")
    return "".join(out)


# ---- parsing -------------------------------------------------------------------------------------------

def _statements(text: str):
    """Yield (line, statement) with comments dropped; `;` inside a quoted string does not end a statement."""
    i, n, line = 0, len(text), 1
    buf: list[str] = []
    start_line = None
    while i < n:
        ch = text[i]
        if ch == "'":
            j = i + 1
            while True:
                k = text.find("'", j)
                if k < 0:
                    raise SqlTextError(f"line {line}: a quoted string never ends")
                if k + 1 < n and text[k + 1] == "'":
                    j = k + 2
                    continue
                break
            chunk = text[i:k + 1]
            if start_line is None:
                start_line = line
            buf.append(chunk)
            line += chunk.count("\n")
            i = k + 1
            continue
        if ch == "-" and text.startswith("--", i):
            k = text.find("\n", i)
            i = n if k < 0 else k
            continue
        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                yield start_line or line, stmt
            buf, start_line = [], None
            i += 1
            continue
        if ch == "\n":
            line += 1
        if start_line is None and not ch.isspace():
            start_line = line
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        raise SqlTextError(f"line {start_line}: statement does not end with ';'")


_INSERT = re.compile(r"\AINSERT INTO ([a-z_]+)\(([a-z_,]+)\) VALUES\((.*)\)\Z", re.S)
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?")


def _values(src: str, line: int) -> list[Any]:
    vals: list[Any] = []
    i, n = 0, len(src)
    while True:
        while i < n and src[i] in " \t\n":
            i += 1
        if i >= n:
            raise SqlTextError(f"line {line}: missing value")
        if src[i] == "'":
            j, parts = i + 1, []
            while True:
                k = src.find("'", j)
                if k < 0:
                    raise SqlTextError(f"line {line}: a quoted string never ends")
                parts.append(src[j:k])
                if k + 1 < n and src[k + 1] == "'":
                    parts.append("'")
                    j = k + 2
                    continue
                i = k + 1
                break
            vals.append("".join(parts))
        elif src.startswith("NULL", i):
            vals.append(None)
            i += 4
        else:
            m = _NUMBER.match(src, i)
            if not m:
                raise SqlTextError(f"line {line}: only quoted text, numbers and NULL may appear as values")
            tok = m.group(0)
            vals.append(float(tok) if (m.group(1) or m.group(2)) else int(tok))
            i = m.end()
        while i < n and src[i] in " \t\n":
            i += 1
        if i >= n:
            return vals
        if src[i] != ",":
            raise SqlTextError(f"line {line}: expected ',' between values")
        i += 1


def _norm_ws(s: str) -> str:
    return " ".join(s.split())


def parse(text: str) -> Rows:
    rows = empty()
    ddl = {_norm_ws(t.ddl): t.name for t in TABLES}
    seen_ddl: set[str] = set()
    user_version = None
    for line, stmt in _statements(text):
        head = stmt[:40].upper()
        if head.startswith("PRAGMA"):
            m = re.fullmatch(r"PRAGMA user_version=(\d+)", stmt)
            if not m:
                raise SqlTextError(f"line {line}: only `PRAGMA user_version=N` is allowed")
            user_version = int(m.group(1))
            continue
        if head.startswith("CREATE"):
            name = ddl.get(_norm_ws(stmt))
            if not name:
                raise SqlTextError(f"line {line}: CREATE statement is not one the library tool writes")
            seen_ddl.add(name)
            continue
        m = _INSERT.match(stmt)
        if not m:
            raise SqlTextError(f"line {line}: unexpected statement (only the tool's CREATE TABLE and "
                               f"INSERT INTO ... VALUES(...) are allowed)")
        table = BY_NAME.get(m.group(1))
        if table is None:
            raise SqlTextError(f"line {line}: unknown table {m.group(1)!r}")
        cols = tuple(m.group(2).split(","))
        if cols != table.columns:
            raise SqlTextError(f"line {line}: {table.name} columns must be ({','.join(table.columns)})")
        vals = _values(m.group(3), line)
        if len(vals) != len(cols):
            raise SqlTextError(f"line {line}: {len(vals)} values for {len(cols)} columns")
        rows[table.name].append(dict(zip(cols, vals)))
    if user_version is None or not 1 <= user_version <= USER_VERSION:
        raise SqlTextError(f"user_version is {user_version}, expected {USER_VERSION}")
    missing = [t.name for t in TABLES if t.name not in seen_ddl and ADDED_IN.get(t.name, 1) <= user_version]
    newer = [t.name for t in TABLES if t.name in seen_ddl and ADDED_IN.get(t.name, 1) > user_version]
    if newer:
        raise SqlTextError(f"user_version {user_version} has no table {', '.join(newer)}")
    if missing:
        raise SqlTextError(f"missing CREATE TABLE for {', '.join(missing)}")
    return sort_rows(rows)
