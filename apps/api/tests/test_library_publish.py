# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 4.8: `python -m studio.library publish` on a seeded test database."""
import difflib
import hashlib
import uuid

import pytest
from sqlalchemy import text

from conftest import Person
from libraryhelpers import CRITERIA, prompt_version, rubric_version
from studio import library
from studio.config import get_settings
from studio.db import owner_engine
from studio.library import __main__ as cli
from studio.library import schema, tool
from studio.library.publish import PublishRefused, publish
from studio.library.schema import jtext

KEY = "cards.shot"
V6 = str(uuid.UUID(int=6))


@pytest.fixture
def lib(tmp_path, monkeypatch):
    rows = schema.empty()
    rows["prompts"] = [{"key": KEY, "title": "Shot card", "scenario_key": "closeup",
                        "model_families": jtext(["flux"]), "source_entry_id": None}]
    rows["prompt_versions"] = [prompt_version(KEY, n, f"Version {n} for {{{{subject}}}}.",
                                              status="live" if n == 6 else "retired", vid=str(uuid.UUID(int=n)))
                               for n in range(1, 7)]
    rows["rubrics"] = [{"key": "keyframe-basics", "title": "Keyframe basics", "applies_to": jtext(["keyframe"]),
                        "source_entry_id": None}]
    rows["rubric_versions"] = [rubric_version("keyframe-basics", 1, CRITERIA)]
    d = tmp_path / "library"
    tool.save(rows, d)
    monkeypatch.setenv("STUDIO_LIBRARY_PATH", str(tool.sqlite_path(d)))
    library.clear_cache()
    yield d
    library.clear_cache()


def files(d):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (tool.sqlite_path(d), tool.sql_path(d))}


def candidate(person):
    r = person.client.post(f"/api/prompts/{KEY}/versions",
                           json={"text": "Warmer six for {{subject}}, looking past the lens.", "why": "Fewer lens stares."})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def run(company_id, cand, *, won=True, rubric=None):
    rubric = rubric or library.current().live_rubric_version("keyframe-basics").id
    with owner_engine().begin() as c:
        c.execute(text(
            "insert into eval_runs (company_id, prompt_key, candidate_version_id, live_version_id, rubric_version_id, "
            "eval_set_ref, status, candidate_mean, live_mean, candidate_passed, live_passed, cases, won, finished_at) "
            "values (:c, :k, :cand, :live, :r, 'my-secret-set', 'done', 0.82, 0.71, 9, 7, 10, :won, now())"),
            {"c": company_id, "k": KEY, "cand": cand, "live": V6, "r": rubric, "won": won})


def go(person, d, version="6.1", **kw):
    return publish(KEY, version, company=person.company_id, database_url=get_settings().owner_url, directory=d, **kw)


def test_publish_a_winner(lib, person):
    candidate_id = candidate(person)
    run(person.company_id, candidate_id)
    before = tool.sql_path(lib).read_text()
    line = go(person, lib)
    assert line == f"{KEY} v7 (candidate) from company version 6.1"
    after = tool.sql_path(lib).read_text()
    changed = [ln for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
               if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
    assert len(changed) == 1 and changed[0].startswith("+INSERT INTO prompt_versions")
    library.clear_cache()
    v7 = library.current().versions(KEY)[-1]
    assert (v7.number, v7.status, v7.source, v7.why) == (7, "candidate", "company", "Fewer lens stares.")
    assert v7.evidence == {"won": True, "beat": "v6", "rubric": "keyframe-basics v1", "candidate_mean": 0.82,
                           "live_mean": 0.71, "candidate_passed": 9, "live_passed": 7, "cases": 10}
    for private in (person.company_id, person.name, person.email, "my-secret-set", candidate_id):
        assert private not in after  # no company, user or case data
    assert library.current().live_prompt_version(KEY).label == "6"
    with pytest.raises(PublishRefused, match="already has this text"):
        go(person, lib)


def test_publish_without_evidence_is_refused(lib, person):
    vid = candidate(person)
    before = files(lib)
    with pytest.raises(PublishRefused, match="no won eval run"):
        go(person, lib)
    run(person.company_id, vid, won=False)
    assert cli.main(["--dir", str(lib), "publish", KEY, "6.1", "--company", person.company_id,
                     "--database-url", get_settings().owner_url]) == 1
    assert files(lib) == before
    with pytest.raises(PublishRefused, match="no version 9.9"):
        go(person, lib, version="9.9")
    with pytest.raises(PublishRefused, match="not in the library"):
        publish("cards.nope", "1", company=person.company_id, database_url=get_settings().owner_url, directory=lib)
    assert files(lib) == before


def test_win_on_a_stale_rubric_is_refused(lib, person):
    vid = candidate(person)
    run(person.company_id, vid)
    with owner_engine().begin() as c:  # the workspace has since made its own rubric version live
        rv = c.execute(text("insert into company_rubric_versions (company_id, rubric_key, label, criteria, "
                            "pass_threshold) values (:c, 'keyframe-basics', '1.1', '[]', 0.7) returning id"),
                       {"c": person.company_id}).scalar()
        c.execute(text("insert into company_rubrics (company_id, rubric_key, live_version_id, live_origin) "
                       "values (:c, 'keyframe-basics', :v, 'company')"), {"c": person.company_id, "v": rv})
    with pytest.raises(PublishRefused, match="no longer live"):
        go(person, lib)


def test_live_changes_the_library_default_only(lib, person, other):
    vid = candidate(person)
    run(person.company_id, vid)
    assert other.client.get(f"/api/prompts/{KEY}").json()["live"]["label"] == "6"  # other is seeded at v6
    with owner_engine().begin() as c:
        c.execute(text("insert into company_prompts (company_id, prompt_key, live_version_id, live_origin) "
                       "values (:c, :k, :v, 'library')"), {"c": other.company_id, "k": KEY, "v": V6})
    assert cli.main(["--dir", str(lib), "publish", KEY, "6.1", "--company", person.company_id, "--live",
                     "--database-url", get_settings().owner_url]) == 0
    library.clear_cache()
    assert library.current().live_prompt_version(KEY).label == "7"
    assert next(v for v in library.current().versions(KEY) if v.number == 6).status == "retired"
    d = other.client.get(f"/api/prompts/{KEY}").json()  # an existing company keeps v6 and sees v7 as a candidate
    assert d["live"]["label"] == "6"
    assert {v["label"]: v["status"] for v in d["versions"]}["7"] == "candidate"
    fresh = Person(name="New Studio")
    assert fresh.signup().status_code == 201
    assert fresh.client.get(f"/api/prompts/{KEY}").json()["live"]["label"] == "7"  # a new company starts at v7
