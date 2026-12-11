# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 4.2: packs.sync seeds companies from the library and offers newer versions as candidates."""
import pytest
from sqlalchemy import text

from jobhelpers import clear_queue
from libraryhelpers import prompt_version
from studio import library
from studio.db import owner_engine, tenant_session
from studio.jobs import registry
from studio.learning import sync
from studio.library import schema, tool
from studio.library.schema import jtext
from studio import prompts


def make_lib(d, numbers=(6,), live=6):
    rows = schema.empty()
    rows["prompts"] = [{"key": "cards.shot", "title": "Shot card", "scenario_key": None,
                        "model_families": jtext(["flux"]), "source_entry_id": None}]
    rows["prompt_versions"] = [
        prompt_version("cards.shot", n, f"v{n} {{{{subject}}}}", status="live" if n == live else
                       ("retired" if n < live else "candidate")) for n in numbers]
    rows["rubrics"] = [{"key": "keyframe-basics", "title": "K", "applies_to": jtext(["keyframe"]),
                        "source_entry_id": None}]
    from libraryhelpers import CRITERIA, rubric_version
    rows["rubric_versions"] = [rubric_version("keyframe-basics", 1, CRITERIA)]
    tool.save(rows, d)
    return rows


@pytest.fixture
def lib_dir(tmp_path, monkeypatch):
    d = tmp_path / "library"
    make_lib(d, numbers=(1, 2, 3, 4, 5, 6))
    monkeypatch.setenv("STUDIO_LIBRARY_PATH", str(tool.sqlite_path(d)))
    library.clear_cache()
    yield d
    library.clear_cache()


def count(sql, **kw):
    with owner_engine().connect() as c:
        return c.execute(text(sql), kw).scalar()


def test_new_company_gets_the_library_live_version(lib_dir, person):
    with tenant_session(person.company_id) as db:
        r = sync.sync_company(db, person.company_id)
    assert r.seeded_prompts == ["cards.shot"] and r.seeded_rubrics == ["keyframe-basics"] and r.newer == {}
    lib = library.current()
    with tenant_session(person.company_id) as db:
        live = db.execute(text("select live_version_id::text, live_origin from company_prompts")).one()
        assert tuple(live) == (lib.live_prompt_version("cards.shot").id, "library")
        assert db.execute(text("select live_version_id::text from company_rubrics")).scalar() == \
            lib.live_rubric_version("keyframe-basics").id
        again = sync.sync_company(db, person.company_id)
    assert again.seeded_prompts == [] and again.seeded_rubrics == []
    # nothing copied: the company holds pointers only
    assert count("select count(*) from company_prompt_versions where company_id = :c", c=person.company_id) == 0


def test_library_v7_is_a_candidate_and_v6_stays_live(lib_dir, person):
    with tenant_session(person.company_id) as db:
        sync.sync_company(db, person.company_id)
    v6 = library.current().live_prompt_version("cards.shot")
    rows = tool.load_rows(lib_dir)
    rows["prompt_versions"].append(prompt_version("cards.shot", 7, "v7 {{subject}}", status="live"))
    for v in rows["prompt_versions"]:
        if v["number"] == 6:
            v["status"] = "retired"  # the library's default for new companies moves to v7
    tool.save(rows, lib_dir)
    library.clear_cache()
    with tenant_session(person.company_id) as db:
        r = sync.sync_company(db, person.company_id)
        assert r.newer == {"cards.shot": ["7"]} and r.notified == 1
        p = prompts.resolve(db, person.company_id, "cards.shot")
        assert p.label == "6" and str(p.version_id) == v6.id  # v6 stays live
        assert db.execute(text("select text from notifications where kind = 'library_update'")).scalar() \
            .startswith("The prompt library has newer versions to try: cards.shot (v7)")
        assert sync.sync_company(db, person.company_id).notified == 0  # told once
    assert count("select count(*) from company_prompt_versions where company_id = :c", c=person.company_id) == 0


def test_packs_sync_job_runs_per_company(lib_dir, person, other):
    from jobhelpers import wait_for
    from studio.jobs.worker import Worker
    clear_queue()
    assert registry.get(sync.KIND) is not None
    mine = [person.company_id, other.company_id]  # other tests' companies are not this test's business
    assert sync.enqueue_all(force=True, only=mine) == 2
    assert sync.enqueue_all(only=mine) == 0  # same digest, already queued
    assert sync.enqueue_all(force=True, only=mine) == 0  # one is still waiting for each

    def seeded():
        return all(count("select count(*) from company_prompts where company_id = :c and prompt_key = 'cards.shot'",
                         c=who.company_id) == 1 for who in (person, other))
    with Worker(["llm"], poll=0.05):
        wait_for(seeded, timeout=20)
    assert count("select count(*) from jobs where company_id = :c and kind = 'packs.sync' and state = 'succeeded'",
                 c=person.company_id) == 1
    clear_queue()
