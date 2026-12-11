# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 6.1-6.3: a significant arena win as promotion and publish evidence, the arena in the model
picks' team rating, and both-bad votes in rejection clusters. Pools, battles and votes are seeded rows."""
import json
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from libraryhelpers import CRITERIA, prompt_version, rubric_version
from peoplehelpers import new_member, uid
from studio import library
from studio.config import get_settings
from studio.db import owner_engine, tenant_session
from studio.evals import feeds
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


def candidate(person):
    r = person.client.post(f"/api/prompts/{KEY}/versions",
                           json={"text": "Warmer six for {{subject}}, looking past the lens.", "why": "Fewer stares."})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def pool(person, project_id, contenders, *, kind="prompt", ref=KEY, battles=10, ref_kind="prompt_version"):
    """A pool with `battles` battles between the first two contenders; returns (pool id, contender ids, battles)."""
    with owner_engine().begin() as c:
        pid = c.execute(text(
            "insert into arena_pools (company_id, project_id, subject_kind, subject_ref, title, status, source, "
            "source_ref) values (:c, :p, :k, :r, 'Pool', 'open', 'eval_run', :s) returning id"),
            {"c": person.company_id, "p": project_id, "k": kind, "r": ref, "s": str(uuid.uuid4())}).scalar_one()
        cids = [c.execute(text("insert into arena_contenders (company_id, pool_id, ref_kind, ref_id, display_name) "
                               "values (:c, :p, :k, :r, :n) returning id"),
                          {"c": person.company_id, "p": pid, "k": ref_kind, "r": x, "n": f"C {x[:6]}"}).scalar_one()
                for x in contenders]
        bids = [c.execute(text(
            "insert into arena_battles (company_id, pool_id, a_contender_id, b_contender_id, a_output, b_output) "
            "values (:c, :p, :a, :b, cast(:o as jsonb), cast(:o as jsonb)) returning id"),
            {"c": person.company_id, "p": pid, "a": cids[0], "b": cids[1],
             "o": json.dumps({"prompt_key": ref if kind == "prompt" else None})}).scalar_one() for _ in range(battles)]
    return str(pid), [str(x) for x in cids], [str(b) for b in bids]


def votes(person, battles, voters, choice="a"):
    with owner_engine().begin() as c:
        for v in voters:
            for b in battles:
                c.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice) "
                               "values (:c, :b, :u, 'a', :ch)"), {"c": person.company_id, "b": b, "u": v, "ch": choice})


# --- 6.1 promotion and publish --------------------------------------------------------------------------------

def test_a_significant_arena_win_promotes_and_publishes_without_an_eval_win(lib, person):
    sc = scene_12b(person)
    cand = candidate(person)
    voters = [uid(person), uid(new_member(person, "director", "Dee")), uid(new_member(person, "artist", "Ari"))]
    pid, _, battles = pool(person, sc.project_id, [cand, V6])
    votes(person, battles, voters)                       # 30 decisive votes from three voters, all for v6.1
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json={})
    assert r.status_code == 200, r.text
    with owner_engine().connect() as c:
        ev = c.execute(text("select evidence from prompt_promotions where company_id = :c and to_version_id = :v "
                            "and kind = 'promote'"), {"c": person.company_id, "v": cand}).scalar()
    assert ev["arena_pool_id"] == pid and ev["arena"]["significant"] and ev["arena"]["decisive_votes"] == 30
    assert [x["ref_id"] for x in ev["ratings"]] == [cand, V6]
    msg = publish(KEY, cand, company=person.company_id, database_url=get_settings().owner_url, directory=lib)
    assert "v7" in msg
    newest = library.load(tool.sqlite_path(lib)).versions(KEY)[-1]
    assert newest.evidence["via"] == "arena" and newest.evidence["beat"] == "v6"
    assert newest.evidence["decisive_votes"] == 30 and person.company_id not in json.dumps(newest.evidence)


def test_a_pool_without_a_significant_win_refuses_naming_the_shortfall(lib, person):
    sc = scene_12b(person)
    cand = candidate(person)
    _, _, battles = pool(person, sc.project_id, [cand, V6])
    votes(person, battles, [uid(person)])                # 10 votes from one person
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json={})
    assert r.status_code == 409 and r.json()["error"] == "arena_not_significant"
    assert "10 of 30 decisive votes" in r.json()["detail"]   # one member: the voter floor is min(3, 1)
    with pytest.raises(PublishRefused):
        publish(KEY, cand, company=person.company_id, database_url=get_settings().owner_url, directory=lib)


def test_with_no_pool_the_eval_refusal_stands(lib, person):
    cand = candidate(person)
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json={})
    assert r.status_code == 409 and r.json()["error"] == "eval_required"


# --- 6.2 model picks ------------------------------------------------------------------------------------------

def test_team_rating_averages_approval_and_arena_win_probability(person):
    sc = scene_12b(person)
    _, _, battles = pool(person, sc.project_id, ["mock:x", "mock:y"], kind="scenario", ref="closeup",
                         battles=25, ref_kind="model")
    v = [uid(person)]
    votes(person, battles[:18], v, "a")
    votes(person, battles[18:], v, "b")
    with tenant_session(person.company_id) as db:
        out = feeds.team_rating(db, "closeup", "mock:x", 0.5, 40)
        assert out["arena"]["decisive_votes"] == 25 and out["arena"]["win_probability"] == pytest.approx(0.7, abs=0.03)
        assert out["team"] == pytest.approx(0.6, abs=0.015)
        assert feeds.team_rating(db, "closeup", "mock:x", None, 0)["team"] == out["arena"]["win_probability"]
        assert feeds.team_rating(db, "other-scenario", "mock:x", 0.5, 40) is None


def test_nineteen_votes_leave_approval_alone(person):
    sc = scene_12b(person)
    _, _, battles = pool(person, sc.project_id, ["mock:x", "mock:y"], kind="scenario", ref="closeup",
                         battles=19, ref_kind="model")
    votes(person, battles, [uid(person)])
    with tenant_session(person.company_id) as db:
        assert feeds.team_rating(db, "closeup", "mock:x", 0.5, 40) is None
    from studio.learning import model_picks
    assert feeds.team_rating in model_picks.TEAM_RATING_HOOKS


# --- 6.3 rejection clusters -----------------------------------------------------------------------------------

def test_three_both_bad_votes_count_in_the_prompts_cluster_without_review_flags(person):
    sc = scene_12b(person)
    _, _, battles = pool(person, sc.project_id, [str(uuid.uuid4()), str(uuid.uuid4())], battles=3)
    with owner_engine().connect() as c:
        flags_before = c.execute(text("select count(*) from review_flags")).scalar()
    for b in battles:
        r = person.client.post(f"/api/arena/battles/{b}/vote", json={"choice": "both_bad",
                                                                     "reason_code": "looks_at_lens"})
        assert r.status_code == 201, r.text
    cl = [x for x in person.client.get("/api/feedback/clusters").json()
          if x["reason"] == "looks_at_lens" and x["prompt_key"] == KEY]
    assert len(cl) == 1 and cl[0]["count"] == 3 and cl[0]["arena_votes"] == 3
    d = person.client.get(f"/api/feedback/clusters/{cl[0]['id']}").json()
    assert {e["battle_id"] for e in d["examples"] if e["kind"] == "arena_battle"} == set(battles)
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from review_flags")).scalar() == flags_before
