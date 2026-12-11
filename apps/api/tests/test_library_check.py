# SPDX-License-Identifier: AGPL-3.0-or-later
"""library check (learning-loop 4.6): each failure names the row; the diff driver prints SQL."""
import os
import pathlib
import shutil
import sqlite3
import subprocess
import textwrap

import pytest

from libraryhelpers import make_library, prompt_version, sample_rows
from studio.config import REPO_ROOT
from studio.library import schema, tool
from studio.library.schema import jtext
from studio.library.check import check
from studio.prompts import registry


@pytest.fixture
def lib(tmp_path):
    d = tmp_path / "library"
    make_library(d)
    (tmp_path / "packs").mkdir()
    return d


def run(d, **kw):
    kw.setdefault("packs_root", d.parent / "packs")
    kw.setdefault("registered", False)
    return check(d, **kw)


def writable(d):
    return sqlite3.connect(tool.sqlite_path(d), isolation_level=None)


def test_clean_library_passes(lib):
    assert run(lib) == []


def test_hand_edited_file_is_drift_naming_the_row(lib):
    with writable(lib) as c:
        c.execute("UPDATE prompt_versions SET text = 'hand edit' WHERE prompt_key='cards.shot' AND number=2")
    problems = run(lib)
    assert any("prompt_versions cards.shot v2: text differ" in p for p in problems), problems


def test_row_only_in_file_is_drift(lib):
    with writable(lib) as c:
        c.execute("INSERT INTO prompts(key,title,scenario_key,model_families,source_entry_id) "
                  "VALUES('sneaky','x',NULL,'[]',NULL)")
    assert any("prompts sneaky: in library.sqlite, not in library.sql" in p for p in run(lib))


@pytest.mark.parametrize("sql, expect", [
    ("CREATE TABLE extra (x TEXT)", "table extra is not one the tool creates"),
    ("CREATE INDEX pv_text ON prompt_versions(text)", "index pv_text is not one the tool creates"),
    ("CREATE TRIGGER t AFTER INSERT ON prompts BEGIN SELECT 1; END", "trigger t is not one the tool creates"),
    ("PRAGMA user_version=7", "user_version is 7, expected 2"),
])
def test_dirty_file(lib, sql, expect):
    with writable(lib) as c:
        c.execute(sql)
    problems = run(lib)
    assert any(expect in p for p in problems), problems


def test_free_pages_are_dirty(lib):
    with writable(lib) as c:
        c.execute("CREATE TABLE scratch (x TEXT)")
        c.executemany("INSERT INTO scratch VALUES (?)", [("x" * 4000,)] * 50)
        c.execute("DROP TABLE scratch")
    problems = run(lib)
    assert any("free page" in p for p in problems), problems


@pytest.mark.parametrize("suffix", ["-wal", "-journal"])
def test_companion_file_is_dirty(lib, suffix):
    tool.sqlite_path(lib).with_name("library.sqlite" + suffix).write_bytes(b"")
    assert any(f"a {suffix} companion" in p for p in run(lib))


def test_corrupt_file_fails(lib):
    p = tool.sqlite_path(lib)
    data = bytearray(p.read_bytes())
    data[4096 * 3: 4096 * 3 + 64] = b"\xff" * 64
    p.write_bytes(bytes(data))
    problems = run(lib)
    assert problems and any("library.sqlite" in x for x in problems), problems


def test_two_live_versions_fail(lib):
    rows = tool.load_rows(lib)
    rows["prompt_versions"].append(prompt_version("cards.shot", 3, "Third {{subject}}.", status="live"))
    tool.save(rows, lib)
    assert any("prompt_versions cards.shot: 2 live versions (v2, v3)" in p for p in run(lib))


# ---- append-only against a git base ------------------------------------------------------------------

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    d = r / "library"
    make_library(d)
    (r / "packs").mkdir()
    git(r, "init", "-q")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    return r


def change(d, fn):
    rows = tool.load_rows(d)
    fn(rows)
    tool.save(rows, d)


def test_rewritten_version_fails_against_base(repo):
    d = repo / "library"

    def edit(rows):
        v = next(v for v in rows["prompt_versions"] if v["prompt_key"] == "cards.shot" and v["number"] == 2)
        v["text"] = "rewritten"
    change(d, edit)
    problems = run(d, base="HEAD", packs_root=repo / "packs")
    assert any("prompt_versions cards.shot v2: text changed since HEAD" in p for p in problems), problems


def test_deleted_row_fails_against_base(repo):
    d = repo / "library"
    change(d, lambda rows: rows["prompt_versions"].pop(0))
    assert any("prompt_versions cards.shot v1: deleted since HEAD" in p
               for p in run(d, base="HEAD", packs_root=repo / "packs"))


def test_changed_criteria_fail_against_base(repo):
    d = repo / "library"

    def edit(rows):
        rows["rubric_versions"][0]["criteria"] = schema.jtext([{"key": "gaze", "weight": 1}])
    change(d, edit)
    assert any("rubric_versions keyframe-basics v1: criteria changed" in p
               for p in run(d, base="HEAD", packs_root=repo / "packs"))


def test_status_change_and_new_version_pass_against_base(repo):
    d = repo / "library"

    def edit(rows):
        for v in rows["prompt_versions"]:
            if v["prompt_key"] == "cards.shot" and v["status"] == "live":
                v["status"] = "retired"
        rows["prompt_versions"].append(prompt_version("cards.shot", 3, "New {{subject}}.",
                                                      variables=[{"name": "subject", "trust": "trusted"}]))
    change(d, edit)
    assert run(d, base="HEAD", packs_root=repo / "packs") == []


def test_library_new_since_base_passes(tmp_path):
    r = tmp_path / "repo"
    (r / "packs").mkdir(parents=True)
    git(r, "init", "-q")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "--allow-empty", "-qm", "empty")
    rows = sample_rows()
    for v in rows["prompt_versions"]:  # new versions declare each variable's trust (agent-security 2.2)
        v["variables"] = jtext([{"name": "subject", "trust": "trusted"}])
    make_library(r / "library", rows)
    assert run(r / "library", base="HEAD", packs_root=r / "packs") == []


# ---- pack drift and registered keys ------------------------------------------------------------------

def write_prompt_pack(root, text):
    p = root / "demo"
    (p / "entries").mkdir(parents=True, exist_ok=True)
    (p / "pack.yaml").write_text("name: demo\nversion: 1.0.0\nlicence: CC-BY-4.0\ndescription: Demo pack.\n")
    (p / "entries" / "still.md").write_text(textwrap.dedent(f"""\
        ---
        id: still
        kind: prompt
        title: Still
        key: cards.shot
        model_families: [flux]
        variables: [subject]
        sources: [A source]
        ---
        {text}
        """))


def test_pack_prompt_without_library_version_fails_naming_entry_and_key(lib):
    write_prompt_pack(lib.parent / "packs", "Edited in the pack, {{subject}}.")
    assert any("pack demo: entry still: prompt cards.shot matches no library version" in p for p in run(lib))


def test_pack_prompt_matching_any_version_passes(lib):
    write_prompt_pack(lib.parent / "packs", "Shot of {{subject}}.")  # equals cards.shot v1
    assert run(lib) == []


def test_registered_key_without_row_fails(lib, monkeypatch):
    monkeypatch.setattr(registry, "discover", lambda: {
        "cards.new": registry.Default("cards.new", "x", "x", None, (), "studio.demo")})
    problems = run(lib, registered=True)
    assert problems == ["prompt key cards.new is registered in studio.demo but has no library row "
                        "(run `python -m studio.library import-defaults`)"]


# ---- the diff driver -----------------------------------------------------------------------------------

def test_git_diff_prints_sql_for_the_binary(repo):
    shutil.copy(REPO_ROOT / ".gitattributes", repo / ".gitattributes")
    git(repo, "config", "diff.sqlite3.textconv", str(REPO_ROOT / "scripts" / "sqlite-textconv"))
    change(repo / "library", lambda rows: rows["prompt_versions"].append(
        prompt_version("cards.shot", 3, "A brand new line about {{subject}}.", status="candidate")))
    out = git(repo, "diff", "--", "library/library.sqlite")
    assert "Binary files" not in out
    assert "+INSERT INTO" in out and "A brand new line about {{subject}}." in out


def test_repo_library_check_passes():
    """`make test` runs this: the committed library agrees with its text, packs and registered keys."""
    assert check() == []
