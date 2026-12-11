# SPDX-License-Identifier: AGPL-3.0-or-later
"""The shipped library's tables: one definition used to build the file, to write and parse its text twin, and
to check that a committed file holds nothing the tool would not write.

Plain tables only: no indexes beyond the ones UNIQUE and PRIMARY KEY make, no triggers, no views, no blobs.
JSON columns hold sorted-key JSON text. Rows are append-only: once committed, only a `status` column may
change (see `check`).
"""
from __future__ import annotations

import dataclasses
import json
from typing import Any

USER_VERSION = 2       # PRAGMA user_version of a library file this code reads and writes
SCHEMA_VERSION = "2"   # also kept in meta, so the text twin says which layout it is

PROMPT_STATUSES = ("live", "candidate", "retired")
SOURCES = ("person", "pack", "company")
VERDICTS = ("approved", "rejected")


@dataclasses.dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[str, ...]
    key: tuple[str, ...]          # what names a row in messages and identifies it across versions
    order: tuple[str, ...]        # canonical row order in the text twin
    json: tuple[str, ...] = ()    # columns holding JSON text
    mutable: tuple[str, ...] = () # the only columns a committed row may change
    ddl: str = ""


def _t(name, columns, key, order, ddl, json_cols=(), mutable=()) -> Table:
    return Table(name, tuple(columns), tuple(key), tuple(order), tuple(json_cols), tuple(mutable), ddl.strip())


TABLES: tuple[Table, ...] = (
    _t("meta", ("key", "value"), ("key",), ("key",), """
CREATE TABLE meta (
  key TEXT PRIMARY KEY NOT NULL,
  value TEXT NOT NULL
)""", mutable=("value",)),
    _t("prompts", ("key", "title", "scenario_key", "model_families", "source_entry_id"), ("key",), ("key",), """
CREATE TABLE prompts (
  key TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  scenario_key TEXT,
  model_families TEXT NOT NULL,
  source_entry_id TEXT
)""", json_cols=("model_families",)),
    _t("prompt_versions",
       ("id", "prompt_key", "number", "text", "variables", "status", "why", "source", "source_ref", "evidence",
        "created_at", "created_by"),
       ("prompt_key", "number"), ("prompt_key", "number"), """
CREATE TABLE prompt_versions (
  id TEXT PRIMARY KEY NOT NULL,
  prompt_key TEXT NOT NULL REFERENCES prompts(key),
  number INTEGER NOT NULL CHECK (number >= 1),
  text TEXT NOT NULL,
  variables TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('live', 'candidate', 'retired')),
  why TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('person', 'pack', 'company')),
  source_ref TEXT,
  evidence TEXT,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,
  UNIQUE (prompt_key, number)
)""", json_cols=("variables", "evidence"), mutable=("status",)),
    _t("rubrics", ("key", "title", "applies_to", "source_entry_id"), ("key",), ("key",), """
CREATE TABLE rubrics (
  key TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  applies_to TEXT NOT NULL,
  source_entry_id TEXT
)""", json_cols=("applies_to",)),
    _t("rubric_versions",
       ("id", "rubric_key", "number", "criteria", "pass_threshold", "status", "why", "source", "source_ref",
        "evidence", "created_at", "created_by"),
       ("rubric_key", "number"), ("rubric_key", "number"), """
CREATE TABLE rubric_versions (
  id TEXT PRIMARY KEY NOT NULL,
  rubric_key TEXT NOT NULL REFERENCES rubrics(key),
  number INTEGER NOT NULL CHECK (number >= 1),
  criteria TEXT NOT NULL,
  pass_threshold REAL NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('live', 'candidate', 'retired')),
  why TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('person', 'pack', 'company')),
  source_ref TEXT,
  evidence TEXT,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,
  UNIQUE (rubric_key, number)
)""", json_cols=("criteria", "evidence"), mutable=("status",)),
    _t("eval_sets", ("key", "title", "prompt_key", "rubric_key", "description"), ("key",), ("key",), """
CREATE TABLE eval_sets (
  key TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  prompt_key TEXT REFERENCES prompts(key),
  rubric_key TEXT REFERENCES rubrics(key),
  description TEXT
)"""),
    _t("eval_cases", ("id", "set_key", "number", "inputs", "expected_verdict", "media", "note", "created_at"),
       ("set_key", "number"), ("set_key", "number"), """
CREATE TABLE eval_cases (
  id TEXT PRIMARY KEY NOT NULL,
  set_key TEXT NOT NULL REFERENCES eval_sets(key),
  number INTEGER NOT NULL CHECK (number >= 1),
  inputs TEXT NOT NULL,
  expected_verdict TEXT CHECK (expected_verdict IN ('approved', 'rejected')),
  media TEXT NOT NULL,
  note TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (set_key, number)
)""", json_cols=("inputs", "media")),
    # evals-and-arena (schema 2): the offline harness's baselines and the shipped judges.
    _t("eval_baselines",
       ("id", "set_key", "prompt_version_id", "rubric_version_id", "judge_key", "mean", "passed", "cases",
        "per_case", "tolerance", "recorded_at", "recorded_by"),
       ("set_key", "recorded_at"), ("set_key", "recorded_at", "id"), """
CREATE TABLE eval_baselines (
  id TEXT PRIMARY KEY NOT NULL,
  set_key TEXT NOT NULL REFERENCES eval_sets(key),
  prompt_version_id TEXT NOT NULL REFERENCES prompt_versions(id),
  rubric_version_id TEXT NOT NULL REFERENCES rubric_versions(id),
  judge_key TEXT NOT NULL,
  mean REAL NOT NULL,
  passed INTEGER NOT NULL,
  cases INTEGER NOT NULL,
  per_case TEXT NOT NULL,
  tolerance REAL NOT NULL CHECK (tolerance >= 0 AND tolerance < 1),
  recorded_at TEXT NOT NULL,
  recorded_by TEXT NOT NULL
)""", json_cols=("per_case",)),
    _t("judges", ("key", "judge_model", "judge_prompt_version", "rubric_version_id", "calibration", "created_at"),
       ("key",), ("key",), """
CREATE TABLE judges (
  key TEXT PRIMARY KEY NOT NULL,
  judge_model TEXT NOT NULL,
  judge_prompt_version TEXT NOT NULL,
  rubric_version_id TEXT NOT NULL REFERENCES rubric_versions(id),
  calibration TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (judge_model, judge_prompt_version, rubric_version_id)
)""", json_cols=("calibration",), mutable=("calibration",)),
)

# The schema version a table first appeared in: an older text twin (e.g. `check --base` against a commit
# before the bump) is read without them.
ADDED_IN: dict[str, int] = {"eval_baselines": 2, "judges": 2}

BY_NAME: dict[str, Table] = {t.name: t for t in TABLES}

Row = dict[str, Any]
Rows = dict[str, list[Row]]


def empty() -> Rows:
    return {t.name: [] for t in TABLES}


def jtext(value: Any) -> str:
    """JSON as the library stores it: sorted keys, no ASCII escaping, so diffs read as text."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def sort_rows(rows: Rows) -> Rows:
    out = empty()
    for t in TABLES:
        out[t.name] = sorted(rows.get(t.name, []), key=lambda r, t=t: tuple(_sortable(r[c]) for c in t.order))
    return out


def _sortable(v: Any) -> tuple[int, Any]:
    if v is None:
        return (0, "")
    if isinstance(v, (int, float)):
        return (1, v)
    return (2, str(v))


def row_name(table: Table, row: Row) -> str:
    """How messages name a row: `prompt_versions keyframe.still v2`, `prompts keyframe.still`."""
    vals = [row.get(c) for c in table.key]
    if table.key[-1] == "number" and len(vals) == 2:
        return f"{table.name} {vals[0]} v{vals[1]}"
    return f"{table.name} {' '.join(str(v) for v in vals)}"
