# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 7.1 and the API of 7.2: scenario of a shot, the blended ranking, licence fit, query time."""
import time
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from studio.db import owner_engine, tenant_session
from studio.generation import catalog
from studio.generation.catalog import CatalogModel
from studio.generation.providers.contract import ModelSpec
from studio.learning import model_picks
from videotakehelpers import keyframe

GPT, NANO, QWEN = "fal:gpt-image-2.5-sunburst", "fal:nano-banana-2.1", "fal:qwen-image-2.1"
CU = "character-close-up"


def fake_catalog(monkeypatch, ids=(GPT, NANO, QWEN)):
    models = [CatalogModel(ModelSpec(model_id=m, label=m.split(":")[1], kind="image", operations=["image.generate"]),
                           "fal", "Fal", True, available=True) for m in ids]
    monkeypatch.setattr(catalog, "for_company", lambda db, company_id: models)


@pytest.fixture
def film(person):
    return scene_12b(person)


def seed_votes(person, project_id, shot_id, model_id, approvals, rejections):
    """Keyframes made with `model_id` for the shot, each with one current human verdict."""
    rows = [("approved", None)] * approvals + [("rejected", "looks_at_lens")] * rejections
    with owner_engine().begin() as c:
        for verdict, reason in rows:
            kid = c.execute(text(
                "insert into keyframes (company_id, project_id, shot_id, model_id, provider_id, state) "
                "values (:c, :p, :s, :m, 'fal', 'ready') returning id"),
                {"c": person.company_id, "p": project_id, "s": shot_id, "m": model_id}).scalar_one()
            c.execute(text("insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, "
                           "reason_code) values (:c, :p, 'keyframe', :k, :v, :r)"),
                      {"c": person.company_id, "p": project_id, "k": kid, "v": verdict, "r": reason})


def rank(person, scenario=CU, project_id=None):
    with tenant_session(person.company_id) as db:
        return model_picks.rank(db, person.company_id, scenario, project_id=project_id)


def row(out, mid):
    return next(m for m in out["models"] if m["model_id"] == mid)


def test_shot_list_fields_give_the_scenario(person, film):
    with tenant_session(person.company_id) as db:
        from studio.preproduction.models import Shot
        shot = db.get(Shot, uuid.UUID(film.shot_id))
        assert model_picks.shot_scenario(db, shot).key == CU  # CU, one person in the beat
        scs = model_picks.scenarios(db)
    assert model_picks.scenario_of(scs, {"size": "ms", "people": 2}).key == "dialogue-two-shot"
    assert model_picks.scenario_of(scs, {"size": "CU", "people": 1, "has_text": True}).key == "screen-text"
    assert model_picks.scenario_of(scs, {"move": "Dolly", "output": "take"}).key == "moving-camera"
    assert model_picks.scenario_of(scs, {"move": "dolly", "output": "keyframe"}).key == "general"
    assert model_picks.scenario_of(scs, {"size": "xyz", "people": 0}).key == "general"  # the default


def test_no_votes_blended_is_the_benchmark(person, film, monkeypatch):
    fake_catalog(monkeypatch)
    out = rank(person)
    for mid in (GPT, NANO, QWEN):
        r = row(out, mid)
        assert r["votes"] == 0 and r["team_rating"] is None and r["blended"] == r["benchmark"]
    assert out["models"][0]["model_id"] == GPT and row(out, GPT)["benchmark"] == 1.0
    assert out["formula"].startswith("blended = benchmark")


def test_150_votes_is_30_70_and_a_rejection_lowers_the_rating(person, film, monkeypatch):
    fake_catalog(monkeypatch)
    seed_votes(person, film.project_id, film.shot_id, NANO, approvals=120, rejections=30)
    r = row(rank(person), NANO)
    assert r["votes"] == 150 and r["team_rating"] == 0.8 and r["weight"] == 0.3
    assert r["blended"] == pytest.approx(0.3 * r["benchmark"] + 0.7 * 0.8, abs=1e-4)
    assert "30% benchmark, 70% team rating from 150 verdicts" in r["reason"]
    # half way: 75 votes → w = 0.5
    seed_votes(person, film.project_id, film.shot_id, GPT, approvals=75, rejections=0)
    g = row(rank(person), GPT)
    assert g["weight"] == 0.5 and g["blended"] == pytest.approx(0.5 * 1.0 + 0.5 * 1.0)
    # votes count only for the shot's scenario
    assert row(rank(person, "general"), NANO)["votes"] == 0
    # one more rejection shows on the next view
    seed_votes(person, film.project_id, film.shot_id, NANO, approvals=0, rejections=1)
    assert row(rank(person), NANO)["team_rating"] == pytest.approx(120 / 151, abs=1e-4)


def test_research_only_top_model_is_skipped_for_client_work(person, film, monkeypatch):
    fake_catalog(monkeypatch)
    with owner_engine().begin() as c:
        c.execute(text("insert into model_licences (company_id, model_id, research_only) values (:c, :m, true)"),
                  {"c": person.company_id, "m": GPT})
        c.execute(text("insert into project_usage (project_id, company_id, intended_use) values (:p, :c, 'client') "
                       "on conflict (project_id) do update set intended_use = 'client'"),
                  {"p": film.project_id, "c": person.company_id})
    out = rank(person, project_id=film.project_id)
    assert out["suggested"] == NANO  # the next best whose licence fits
    gpt = row(out, GPT)
    assert gpt["skipped"] and "research only" in gpt["skipped"] and "client" in gpt["skipped"]
    assert {s["model_id"] for s in out["skipped_above"]} == {GPT}
    # without a project the ranking does not judge licences
    assert rank(person)["suggested"] == GPT


def test_ranking_query_is_fast_on_10k_verdicts(person, film, monkeypatch):
    fake_catalog(monkeypatch)
    with owner_engine().begin() as c:
        c.execute(text(
            "with k as (insert into keyframes (company_id, project_id, shot_id, model_id, provider_id, state) "
            "select :c, :p, :s, (array[:a, :b, :q])[1 + g % 3], 'fal', 'ready' from generate_series(1, 10000) g "
            "returning id), v as (select id, case when random() < 0.7 then 'approved' else 'rejected' end as verdict "
            "from k) insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, "
            "reason_code) select :c, :p, 'keyframe', id, verdict, case when verdict = 'rejected' then "
            "'looks_at_lens' end from v"),
            {"c": person.company_id, "p": film.project_id, "s": film.shot_id, "a": GPT, "b": NANO, "q": QWEN})
    rank(person)  # warm: imports and the first plan
    t = time.perf_counter()
    out = rank(person)
    took = time.perf_counter() - t
    assert sum(m["votes"] for m in out["models"]) == 10000
    assert took < 0.2, f"ranking took {took * 1000:.0f} ms"


def test_model_picks_routes(person, film):
    kid = keyframe(person, film.project_id, film.shot_id)  # made with mock:image
    r = person.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "rejected", "reason": "wrong_scale"})
    assert r.status_code == 201
    r = person.client.get("/api/model-picks", params={"scenario": CU})
    assert r.status_code == 200
    mock = row(r.json(), "mock:image")
    assert mock["votes"] == 1 and mock["team_rating"] == 0.0 and mock["benchmark"] is None
    r = person.client.get(f"/api/model-picks/for-shot/{film.shot_id}", params={"kind": "image"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scenario"]["key"] == CU and body["ranking_url"] == f"/models?scenario={CU}"
    assert person.client.get(f"/api/model-picks/for-shot/{uuid.uuid4()}").status_code == 404


def test_model_picks_carry_only_workspace_aggregates(person, film, monkeypatch):
    """Team rating is the workspace's (design: Model recommendations); nothing per output reaches the reader."""
    from peoplehelpers import new_member, uid
    fake_catalog(monkeypatch)
    seed_votes(person, film.project_id, film.shot_id, NANO, approvals=3, rejections=1)
    artist = new_member(person, "artist", "Ari Artist")
    assert person.client.post(f"/api/projects/{film.project_id}/members",
                              json={"user_id": uid(artist), "role": "client"}).status_code == 201
    r = artist.client.get("/api/model-picks", params={"scenario": CU})
    assert r.status_code == 200
    assert row(r.json(), NANO)["votes"] == 4  # counted, as an aggregate
    with owner_engine().connect() as c:
        ids = [str(i) for i in c.execute(text("select id from keyframes where project_id = :p"),
                                         {"p": film.project_id}).scalars()]
    body = r.text
    assert film.project_id not in body and film.shot_id not in body and not any(i in body for i in ids)
    keys = {k for m in r.json()["models"] for k in m}
    assert keys <= {"model_id", "label", "provider", "benchmark", "benchmark_raw", "benchmark_name", "team_rating",
                    "votes", "weight", "blended", "approval_rate", "avg_cost_usd", "avg_seconds", "reason", "skipped",
                    "arena"}
    assert artist.client.get(f"/api/model-picks/for-shot/{film.shot_id}").status_code in (403, 404)


def test_team_rating_hook_replaces_team_and_adds_arena(person, film, monkeypatch):
    fake_catalog(monkeypatch)
    seed_votes(person, film.project_id, film.shot_id, NANO, approvals=150, rejections=0)
    arena = {"rating": 1080.0, "ci_low": 1040.0, "ci_high": 1120.0, "win_probability": 0.6, "decisive_votes": 25}
    calls = []

    def hook(db, scenario_key, mid, team, votes):
        calls.append((scenario_key, mid, team, votes))
        return {"team": (team + 0.6) / 2, "arena": arena} if mid == NANO else None
    monkeypatch.setattr(model_picks, "TEAM_RATING_HOOKS", [lambda *a: None, hook])
    out = rank(person)
    nano = row(out, NANO)
    assert (CU, NANO, 1.0, 150) in calls
    assert nano["team_rating"] == 0.8 and nano["arena"] == arena
    assert nano["blended"] == pytest.approx(0.3 * nano["benchmark"] + 0.7 * 0.8, abs=1e-4)
    assert row(out, GPT)["arena"] is None and row(out, GPT)["team_rating"] is None
