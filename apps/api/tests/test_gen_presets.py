# SPDX-License-Identifier: AGPL-3.0-or-later
"""7.2: preset chips from packs. The loader reuses learning-loop's pack validator; an invalid entry is skipped
with a warning while the rest of its pack loads; one chip per group except light; the shot plan preselects."""
import pathlib
import uuid
from decimal import Decimal

import pytest

from studio.generation import presets

FIX = pathlib.Path(__file__).parent / "fixtures"
GOOD = FIX / "gen_packs"
REPO_PACKS = pathlib.Path(__file__).resolve().parents[3] / "packs"


def by_id(chips):
    return {c.entry_id: c for c in chips}


def test_invalid_entries_skipped_rest_loads():
    r = presets.load(GOOD)
    ids = set(by_id(r.chips))
    assert {"size-medium", "size-close-up", "lens-35", "lens-50", "light-key", "light-rim", "angle-eye"} == ids
    assert "angle-no-source" not in ids and "angle-no-phrase" not in ids
    text = "\n".join(r.warnings)
    assert "angle-no-source" in text and "source" in text
    assert "angle-no-phrase" in text and "phrase" in text
    c = by_id(r.chips)["lens-35"]
    assert c.pack_id == "good" and c.pack_version == "1.2.0" and c.key == "good/lens-35"
    assert c.sources[0]["url"].startswith("https://") and c.why


def test_no_presets_is_empty_not_an_error():
    r = presets.load(FIX / "gen_packs_none")
    assert r.chips == [] and r.warnings == []
    assert presets.load(FIX / "no-such-folder").chips == []


def test_one_per_group_except_light():
    chips = by_id(presets.load(GOOD).chips)
    sel = presets.choose([], chips["size-medium"])
    sel = presets.choose(sel, chips["size-close-up"])
    assert [c.entry_id for c in sel] == ["size-close-up"]  # close-up replaced medium
    sel = presets.choose(sel, chips["light-key"])
    sel = presets.choose(sel, chips["light-rim"])
    assert {c.entry_id for c in sel} == {"size-close-up", "light-key", "light-rim"}
    sel = presets.choose(sel, chips["light-rim"])  # choosing again changes nothing
    assert len(sel) == 3
    # a client list is normalised the same way: the last size wins, both lights stay, group order kept
    norm = presets.normalise([chips["light-rim"], chips["size-medium"], chips["lens-50"],
                              chips["size-close-up"], chips["light-key"]])
    assert [c.entry_id for c in norm] == ["size-close-up", "lens-50", "light-key", "light-rim"]


def test_preselect_from_shot_plan():
    chips = presets.load(GOOD).chips
    got = presets.preselect({"size": "close up", "angle": "Eye level", "lens_mm": Decimal("35"), "move": None},
                            chips)
    assert [c.entry_id for c in got] == ["size-close-up", "angle-eye", "lens-35"]
    assert presets.preselect({"lens_mm": 85}, chips) == []


def test_repo_packs_load_cleanly_and_35mm_preselects():
    r = presets.load(REPO_PACKS)
    assert r.warnings == []
    groups = {c.group for c in r.chips}
    assert groups == set(presets.GROUPS)
    got = presets.preselect({"lens_mm": 35}, r.chips)
    assert len(got) == 1 and got[0].group == "lens" and "35" in got[0].label


# --- API ------------------------------------------------------------------------------------------

@pytest.fixture
def fixture_presets(database):
    presets.sync(GOOD)
    yield
    presets.sync()


def make_shot(person, pid, **plan):
    from studio.db import tenant_session
    from studio.preproduction.models import Shot
    with tenant_session(person.company_id) as db:
        s = Shot(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(pid), code="12B", **plan)
        db.add(s)
        db.flush()
        return str(s.id)


def test_get_presets_groups_and_preselect(person, other, fixture_presets):
    pid = person.project("Chips")["id"]
    body = person.client.get("/api/presets").json()
    assert [g["group"] for g in body["groups"]] == ["size", "angle", "lens", "light"]
    assert {g["group"]: g["multi"] for g in body["groups"]}["light"] is True
    lens = next(g for g in body["groups"] if g["group"] == "lens")["chips"]
    assert lens[0]["phrase"] and lens[0]["why"] and lens[0]["sources"] and lens[0]["pack_version"] == "1.2.0"
    assert body["empty_message"] is None and any("angle-no-source" in w for w in body["warnings"])
    assert body["preselected"] == []

    sid = make_shot(person, pid, size="CU", lens_mm=Decimal("35"))
    body = person.client.get(f"/api/presets?shot_id={sid}").json()
    assert body["preselected"] == ["good/size-close-up", "good/lens-35"]
    # another workspace cannot use a shot id to probe
    assert other.client.get(f"/api/presets?shot_id={sid}").status_code == 404


def test_get_presets_when_none_installed(person, database):
    presets.sync(FIX / "gen_packs_none")
    try:
        body = person.client.get("/api/presets").json()
        assert body["groups"] == [] and "No presets are installed" in body["empty_message"]
    finally:
        presets.sync()
