# SPDX-License-Identifier: AGPL-3.0-or-later
"""Library file (learning-loop 4.5): the schema, canonical text twin, read-only loader and CLI."""
import hashlib
import sqlite3

import pytest

from libraryhelpers import TRICKY, make_library, sample_rows
from studio import library
from studio.library import sqltext, store, tool
from studio.library.__main__ import main as cli


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_dump_build_dump_is_identical(tmp_path):
    make_library(tmp_path)
    first = tool.sql_path(tmp_path).read_text()
    tool.sqlite_path(tmp_path).unlink()
    assert cli(["--dir", str(tmp_path), "build"]) == 0
    assert cli(["--dir", str(tmp_path), "dump"]) == 0
    assert tool.sql_path(tmp_path).read_text() == first
    # and the text keeps awkward values exactly
    assert sqltext.parse(first)["prompt_versions"][1]["text"] == TRICKY


def test_build_leaves_an_unchanged_file_alone(tmp_path):
    make_library(tmp_path)
    before = sha(tool.sqlite_path(tmp_path))
    assert tool.build(tmp_path) is False
    assert sha(tool.sqlite_path(tmp_path)) == before


def test_text_is_sorted_one_insert_per_row(tmp_path):
    make_library(tmp_path)
    lines = [ln for ln in tool.sql_path(tmp_path).read_text().splitlines() if ln.startswith("INSERT INTO prompt_v")]
    assert len(lines) == 3
    assert "'cards.shot',1," in lines[0] and "'cards.shot',2," in lines[1] and "'keyframe.still',1," in lines[2]


def test_loader_opens_read_only_and_refuses_writes(tmp_path):
    make_library(tmp_path)
    path = tool.sqlite_path(tmp_path)
    before = sha(path)
    conn = store.connect_readonly(path)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE prompt_versions SET text = 'changed'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("ATTACH DATABASE ':memory:' AS other")
    conn.close()
    assert "mode=ro" in store.uri(path) and "immutable=1" in store.uri(path)
    assert sha(path) == before


def test_loader_reads_and_caches_by_digest(tmp_path):
    make_library(tmp_path)
    path = tool.sqlite_path(tmp_path)
    lib = library.load(path)
    assert lib.live_prompt_version("cards.shot").number == 2
    assert lib.live_prompt_version("cards.shot").text == TRICKY
    assert [v.number for v in lib.versions("cards.shot")] == [1, 2]
    assert lib.live_rubric_version("keyframe-basics").criteria[0]["key"] == "gaze"
    assert lib.eval_cases["gaze-set"][0].inputs == {"subject": "Nell"}
    assert library.load(path) is lib
    v1 = lib.versions("cards.shot")[0]
    assert lib.prompt_version(v1.id) == v1
    with pytest.raises(library.LibraryKeyMissing, match="nope"):
        lib.prompt("nope")


def test_reading_and_resolving_leaves_the_file_unchanged(tmp_path, monkeypatch):
    """A promotion is tenant state in Postgres; here we stand in with every read the app does."""
    make_library(tmp_path)
    path = tool.sqlite_path(tmp_path)
    before = sha(path)
    library.clear_cache()
    lib = library.load(path)
    for key in lib.prompts:
        lib.live_prompt_version(key)
    store.read(path)
    assert sha(path) == before
    assert not list(tmp_path.glob("library.sqlite-*"))


@pytest.mark.parametrize("bad, msg", [
    ("ATTACH DATABASE '/tmp/x' AS x;", "unexpected statement"),
    ("INSERT INTO prompts(key,title,scenario_key,model_families,source_entry_id) "
     "VALUES((SELECT 1),'t',NULL,'[]',NULL);", "only quoted text"),
    ("INSERT INTO users(key) VALUES('x');", "unknown table"),
    ("CREATE TABLE extra (x TEXT);", "not one the library tool writes"),
    ("PRAGMA writable_schema=1;", "user_version"),
])
def test_parse_refuses_anything_but_data(tmp_path, bad, msg):
    make_library(tmp_path)
    text = tool.sql_path(tmp_path).read_text() + bad + "\n"
    with pytest.raises(sqltext.SqlTextError, match=msg):
        sqltext.parse(text)


def test_repo_library_file_matches_its_text():
    assert tool.dump_text(tool.sqlite_path()) == tool.sql_path().read_text()
    assert sample_rows()  # helper sanity
