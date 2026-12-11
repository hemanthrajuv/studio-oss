# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 2.3 (pack loader) and 2.4 (craft index endpoints)."""
import pathlib
import shutil

import pytest
from sqlalchemy import text

from peoplehelpers import new_member
from studio.db import owner_engine
from studio.learning import packs_loader

REPO_PACKS = pathlib.Path(__file__).resolve().parents[3] / "packs"
GOOD = ("camera-presets", "lighting-presets", "composition-rubric")


@pytest.fixture
def four_packs(tmp_path, database):
    root = tmp_path / "packs"
    for name in GOOD:
        shutil.copytree(REPO_PACKS / name, root / name)
    bad = root / "bad-pack"
    (bad / "entries").mkdir(parents=True)
    (bad / "pack.yaml").write_text("name: bad-pack\nversion: 1.0.0\nlicence: CC-BY-4.0\ndescription: Broken.\n")
    (bad / "entries" / "n.yaml").write_text("id: unsourced\nkind: note\ntitle: No source\ntext: Nothing cited.\n")
    yield root
    packs_loader.load(REPO_PACKS)


def rows(sql, **kw):
    with owner_engine().connect() as c:
        return c.execute(text(sql), kw).all()


def test_one_bad_pack_of_four(four_packs, person):
    r = packs_loader.load(four_packs)
    assert r.error is None
    assert sorted(p["name"] for p in r.packs if p["status"] == "ok") == sorted(GOOD)
    assert [p["name"] for p in r.invalid] == ["bad-pack"]
    assert "unsourced" in r.invalid[0]["error"]
    assert {x[0] for x in rows("select distinct pack from pack_entries")} == set(GOOD)
    assert rows("select status, error from packs_installed where name = 'bad-pack'")[0][0] == "invalid"
    health = person.client.get("/api/health").json()
    assert health["packs"]["camera-presets"] == "ok"
    assert health["packs"]["bad-pack"] == "invalid"  # no error text on the unauthenticated endpoint
    listed = {p["name"]: p for p in person.client.get("/api/packs").json()}
    assert listed["bad-pack"]["status"] == "invalid" and listed["bad-pack"]["entries"] == 0
    assert "unsourced" in listed["bad-pack"]["error"]  # the signed-in list names the problem
    assert listed["camera-presets"]["entries"] > 0


def test_presets_come_from_the_loader(four_packs, person):
    packs_loader.load(four_packs)
    got = {(p, e) for p, e in rows("select pack_id, entry_id from preset_entries")}
    assert got and {p for p, _ in got} == {"camera-presets", "lighting-presets"}
    groups = [g["group"] for g in person.client.get("/api/presets").json()["groups"]]
    assert groups[:2] == ["size", "angle"] and "light" in groups


def test_removing_a_pack_removes_its_entries(four_packs, person):
    packs_loader.load(four_packs)
    assert rows("select count(*) from pack_entries where pack = 'lighting-presets'")[0][0] > 0
    shutil.rmtree(four_packs / "lighting-presets")
    packs_loader.load(four_packs)
    assert rows("select count(*) from pack_entries where pack = 'lighting-presets'")[0][0] == 0
    assert rows("select count(*) from packs_installed where name = 'lighting-presets'")[0][0] == 0
    assert rows("select count(*) from preset_entries where pack_id = 'lighting-presets'")[0][0] == 0


def test_two_folders_one_pack_name(four_packs):
    shutil.copytree(four_packs / "camera-presets", four_packs / "zz-camera-copy")
    r = packs_loader.load(four_packs)
    bad = {p["name"]: p["error"] for p in r.invalid}
    assert any("already used by folder camera-presets" in e for e in bad.values())


def test_reload_is_owner_only(person):
    assert new_member(person, "producer", "Pat").client.post("/api/packs/reload").status_code == 403
    r = person.client.post("/api/packs/reload")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["error"] is None and body["entries"] > 0 and body["presets"] > 0
    assert {p["name"] for p in body["packs"]} >= {"camera-presets", "composition-rubric", "story-rubric"}


# ---- 2.4 search and entries ---------------------------------------------------------------------------

def test_search_gaze_returns_the_entry_with_sources(person):
    packs_loader.load(REPO_PACKS)
    hits = person.client.get("/api/packs/search", params={"q": "gaze"}).json()
    ids = [(h["pack"], h["entry_id"]) for h in hits]
    assert ("composition-rubric", "eyeline-and-the-lens") in ids
    hit = next(h for h in hits if h["entry_id"] == "eyeline-and-the-lens")
    assert hit["sources"] and hit["sources"][0]["title"] and hit["licence"] == "CC-BY-4.0"
    assert "gaze" in hit["snippet"].lower()
    only_rubrics = person.client.get("/api/packs/search", params={"q": "gaze", "kind": "rubric"}).json()
    assert only_rubrics and {h["kind"] for h in only_rubrics} == {"rubric"}
    entry = person.client.get("/api/packs/composition-rubric/entries/eyeline-and-the-lens").json()
    assert entry["kind"] == "note" and "gaze" in entry["body"]["text"] and entry["sources"]
    assert entry["pack_version"] and entry["licence"] == "CC-BY-4.0"


def test_search_edge_cases(person):
    packs_loader.load(REPO_PACKS)
    assert person.client.get("/api/packs/search", params={"q": "zzqqxx"}).json() == []
    # websearch syntax never errors, even with stray operators
    assert person.client.get("/api/packs/search", params={"q": '"unclosed -or OR'}).status_code == 200
    assert person.client.get("/api/packs/composition-rubric/entries/nope").status_code == 404
    assert person.client.get("/api/packs/search").status_code == 422
