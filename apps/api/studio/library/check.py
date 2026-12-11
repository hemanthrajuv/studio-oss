# SPDX-License-Identifier: AGPL-3.0-or-later
"""`python -m studio.library check [--base <ref>]`: the repository's guard on the library file.

Fails (each problem names the file, table and row) when
  - library.sql does not parse, or is not in the tool's canonical form;
  - drift: library.sqlite's rows differ from library.sql's;
  - the file is dirty: a table, index, trigger or view the tool does not create, a wrong user_version, free
    pages, a -wal / -journal / -shm companion, or a failed integrity_check;
  - with --base: a row that existed at <ref> was deleted or changed in anything but `status`;
  - a prompt or rubric has more than one live version, or a version names a key with no row;
  - pack drift: a repository pack's prompt or rubric matches no library version of its key;
  - a code-registered prompt key has no library row;
  - with --base: a prompt version new since <ref> leaves a variable's trust undeclared (studio.prompts.trust).
"""
from __future__ import annotations

import pathlib
import sqlite3
import subprocess

from studio.config import REPO_ROOT
from studio.library import sqltext, store, tool
from studio.library.schema import BY_NAME, TABLES, USER_VERSION, Row, Rows, Table, empty, row_name

COMPANIONS = ("-wal", "-journal", "-shm")


def _keyed(table: Table, rows: list[Row]) -> dict[tuple, Row]:
    return {tuple(r.get(c) for c in table.key): r for r in rows}


def _diff_rows(a: Rows, b: Rows, a_name: str, b_name: str) -> list[str]:
    out = []
    for t in TABLES:
        ka, kb = _keyed(t, a[t.name]), _keyed(t, b[t.name])
        for k in sorted(set(ka) | set(kb), key=str):
            ra, rb = ka.get(k), kb.get(k)
            if ra is None:
                out.append(f"{row_name(t, rb)}: in {b_name}, not in {a_name}")
            elif rb is None:
                out.append(f"{row_name(t, ra)}: in {a_name}, not in {b_name}")
            else:
                cols = [c for c in t.columns if ra.get(c) != rb.get(c)]
                if cols:
                    out.append(f"{row_name(t, ra)}: {', '.join(cols)} differ between {a_name} and {b_name}")
    return out


def _expected_master() -> set[tuple]:
    conn = sqlite3.connect(":memory:")
    try:
        for t in TABLES:
            conn.execute(t.ddl)
        return set(conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall())
    finally:
        conn.close()


def dirty(path: pathlib.Path) -> list[str]:
    """Anything in the binary file the tool would not write."""
    out = []
    for suffix in COMPANIONS:
        if path.with_name(path.name + suffix).exists():
            out.append(f"{path.name}: a {suffix} companion file exists (the tool never leaves one; delete it "
                       f"after checking nothing is lost, then run build)")
    conn = store.connect_readonly(path)
    try:
        uv = conn.execute("PRAGMA user_version").fetchone()[0]
        if uv != USER_VERSION:
            out.append(f"{path.name}: user_version is {uv}, expected {USER_VERSION}")
        have = set(conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall())
        want = _expected_master()
        for typ, name, _tbl, _sql in sorted(have - want, key=str):
            what = "differs from the tool's" if any(w[1] == name for w in want) else "is not one the tool creates"
            out.append(f"{path.name}: {typ} {name} {what}")
        for typ, name, _tbl, _sql in sorted(want - have, key=str):
            if not any(h[1] == name for h in have):
                out.append(f"{path.name}: {typ} {name} is missing")
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
        if free:
            out.append(f"{path.name}: {free} free page(s); the tool vacuums every file it writes (run build --force)")
        res = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        if res != ["ok"]:
            out.append(f"{path.name}: integrity_check failed: {'; '.join(res[:5])}")
    except sqlite3.DatabaseError as e:
        out.append(f"{path.name}: not a readable library file ({e})")
    finally:
        conn.close()
    return out


def rules(rows: Rows) -> list[str]:
    out = []
    for parent, versions, fk in (("prompts", "prompt_versions", "prompt_key"),
                                 ("rubrics", "rubric_versions", "rubric_key")):
        keys = {r["key"] for r in rows[parent]}
        live: dict[str, list[int]] = {}
        for v in rows[versions]:
            if v[fk] not in keys:
                out.append(f"{row_name(BY_NAME[versions], v)}: no {parent} row for {v[fk]!r}")
            if v["status"] == "live":
                live.setdefault(v[fk], []).append(v["number"])
        for k, nums in sorted(live.items()):
            if len(nums) > 1:
                out.append(f"{versions} {k}: {len(nums)} live versions ({', '.join(f'v{n}' for n in nums)}); "
                           f"exactly one may be live")
    sets = {r["key"] for r in rows["eval_sets"]}
    for c in rows["eval_cases"]:
        if c["set_key"] not in sets:
            out.append(f"{row_name(BY_NAME['eval_cases'], c)}: no eval_sets row")
    pvs = {r["id"] for r in rows["prompt_versions"]}
    rvs = {r["id"] for r in rows["rubric_versions"]}
    judges = {r["key"] for r in rows["judges"]}
    for b in rows["eval_baselines"]:
        name = row_name(BY_NAME["eval_baselines"], b)
        if b["set_key"] not in sets:
            out.append(f"{name}: no eval_sets row")
        if b["prompt_version_id"] not in pvs:
            out.append(f"{name}: no prompt_versions row {b['prompt_version_id']}")
        if b["rubric_version_id"] not in rvs:
            out.append(f"{name}: no rubric_versions row {b['rubric_version_id']}")
        if b["judge_key"] not in judges:
            out.append(f"{name}: no judges row {b['judge_key']!r}")
    for j in rows["judges"]:
        if j["rubric_version_id"] not in rvs:
            out.append(f"{row_name(BY_NAME['judges'], j)}: no rubric_versions row {j['rubric_version_id']}")
    return out


def base_rows(directory: pathlib.Path, ref: str) -> Rows:
    sql = tool.sql_path(directory).resolve()
    top = subprocess.run(["git", "-C", str(sql.parent), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=True).stdout.strip()
    rel = sql.relative_to(pathlib.Path(top).resolve()).as_posix()
    res = subprocess.run(["git", "-C", top, "show", f"{ref}:{rel}"], capture_output=True, text=True)
    if res.returncode != 0:
        if "does not exist" in res.stderr or "exists on disk, but not in" in res.stderr:
            return empty()  # the library is new since <ref>
        raise ValueError(f"git show {ref}:{rel} failed: {res.stderr.strip()}")
    return sqltext.parse(res.stdout)


def append_only(base: Rows, now: Rows, ref: str) -> list[str]:
    out = []
    for t in TABLES:
        if t.name == "meta":
            continue
        kb, kn = _keyed(t, base[t.name]), _keyed(t, now[t.name])
        for k, rb in kb.items():
            rn = kn.get(k)
            if rn is None:
                out.append(f"{row_name(t, rb)}: deleted since {ref}; library rows are append-only")
                continue
            changed = [c for c in t.columns if c not in t.mutable and rb.get(c) != rn.get(c)]
            if changed:
                out.append(f"{row_name(t, rb)}: {', '.join(changed)} changed since {ref}; only status may "
                           f"change, publish a new version instead")
    return out


def pack_drift(rows: Rows, packs_root: pathlib.Path) -> list[str]:
    from studio.library.packsource import collect
    prompts, rubrics = collect(packs_root)
    out = []
    pv = [(v["prompt_key"], v["text"], v["variables"]) for v in rows["prompt_versions"]]
    for p in prompts:
        if (p.key, p.text, p.variables) not in pv:
            out.append(f"pack {p.pack}: entry {p.entry_id}: prompt {p.key} matches no library version "
                       f"(run `python -m studio.library import-packs`)")
    rv = [(v["rubric_key"], v["criteria"], float(v["pass_threshold"])) for v in rows["rubric_versions"]]
    for r in rubrics:
        if (r.key, r.criteria, r.pass_threshold) not in rv:
            out.append(f"pack {r.pack}: entry {r.entry_id}: rubric {r.key} matches no library version "
                       f"(run `python -m studio.library import-packs`)")
    return out


def missing_registered(rows: Rows) -> list[str]:
    from studio.prompts.registry import discover
    keys = {r["key"] for r in rows["prompts"]}
    return [f"prompt key {k} is registered in {d.module} but has no library row "
            f"(run `python -m studio.library import-defaults`)"
            for k, d in sorted(discover().items()) if k not in keys]


def check(directory: pathlib.Path | None = None, *, base: str | None = None,
          packs_root: pathlib.Path | None = None, registered: bool = True) -> list[str]:
    sql_p, db_p = tool.sql_path(directory), tool.sqlite_path(directory)
    problems: list[str] = []
    try:
        text = sql_p.read_text(encoding="utf-8")
        rows = sqltext.parse(text)
    except FileNotFoundError:
        return [f"{sql_p}: missing"]
    except sqltext.SqlTextError as e:
        return [f"{sql_p.name}: {e}"]
    if not db_p.exists():
        return [f"{db_p}: missing (run `python -m studio.library build`)"]

    file_problems = dirty(db_p)
    problems += file_problems
    try:
        file_rows = store.read(db_p)
    except (sqlite3.DatabaseError, ValueError) as e:
        file_rows = None
        if not file_problems:
            problems.append(f"{db_p.name}: unreadable ({e})")
    if file_rows is not None:
        drift = _diff_rows(file_rows, rows, db_p.name, sql_p.name)
        problems += [f"drift: {d}" for d in drift]
        if not drift and sqltext.render(rows) != text:
            problems.append(f"{sql_p.name}: not in canonical form (run `python -m studio.library dump`)")

    problems += rules(rows)
    if directory is None or any(r["key"] == "redteam" for r in rows["eval_sets"]):
        from studio.agent.redteam import coverage  # agent-security 7.1: every threat has a red-team case
        problems += coverage(rows)
    if base:
        before = base_rows(directory or tool.library_dir(), base)
        problems += append_only(before, rows, base)
        from studio.prompts.trust import problems as trust_problems  # agent-security 2.2
        problems += trust_problems(rows["prompt_versions"], before["prompt_versions"])
    problems += pack_drift(rows, packs_root or REPO_ROOT / "packs")
    if registered:
        problems += missing_registered(rows)
    return problems
