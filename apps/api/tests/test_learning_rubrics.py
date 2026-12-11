# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 6.1 and 6.5: rubric versions, activation, checks on the live version, scoring, agreement."""
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from videotakehelpers import keyframe

KEY = "keyframe-basics"


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()


def library_criteria(person):
    v = person.client.get(f"/api/rubrics/{KEY}").json()["versions"][-1]
    return [{k: c[k] for k in ("key", "name", "how", "weight", "critical")} for c in v["criteria"]]


def new_version(person, extra=True, threshold=0.7):
    crit = library_criteria(person)
    if extra:
        crit.append({"key": "gaze_target", "name": "Gaze target", "how": "Each look has a named target.",
                     "weight": 0.2, "critical": False})
    return person.client.post(f"/api/rubrics/{KEY}/versions",
                              json={"criteria": crit, "pass_threshold": threshold, "why": "Name the target."})


def test_library_versions_are_read_only_and_edits_make_company_versions(person):
    d = person.client.get(f"/api/rubrics/{KEY}").json()
    [lib] = d["versions"]
    assert lib["origin"] == "library" and lib["read_only"] and lib["status"] == "live" and lib["label"] == "1"
    r = new_version(person)
    assert r.status_code == 201, r.text
    v = r.json()
    assert v["label"] == "2" and v["origin"] == "company" and v["status"] == "other"
    assert [c["key"] for c in v["criteria"] if c["new"]] == ["gaze_target"]
    d = person.client.get(f"/api/rubrics/{KEY}").json()
    assert [x["label"] for x in d["versions"]] == ["2", "1"]  # the earlier version is kept
    assert d["versions"][0]["criteria"][-1]["new"] is True
    bad = person.client.post(f"/api/rubrics/{KEY}/versions", json={"criteria": [], "pass_threshold": 0.7})
    assert bad.status_code == 422
    artist = new_member(person, "artist", "Ari")
    assert artist.client.get(f"/api/rubrics/{KEY}").status_code == 200
    assert new_version(artist).status_code == 403


def _check(person, kid):
    from studio.review import checks, subjects
    with tenant_session(person.company_id) as db:
        s = subjects.load(db, "keyframe", uuid.UUID(kid))
        c = checks.start(db, uuid.UUID(person.company_id), s, force=True)
        return c.id, c.job_id, c.rubric_version


def test_checks_record_the_live_version_after_activation(person, fake):
    sc = scene_12b(person)
    k1 = keyframe(person, sc.project_id, sc.shot_id, n=1)
    old_id, old_job, old_version = _check(person, k1)
    Worker(["llm"]).run(claim_until("llm", old_job))
    assert old_version == 1

    v2 = new_version(person).json()
    r = person.client.post(f"/api/rubrics/{KEY}/versions/{v2['id']}/activate")
    assert r.status_code == 200 and r.json()["status"] == "live"
    live = next(x for x in person.client.get("/api/rubrics").json() if x["key"] == KEY)["live"]
    assert live == {"id": v2["id"], "label": "2", "origin": "company"}

    k2 = keyframe(person, sc.project_id, sc.shot_id, n=2, seed=102)
    new_id, new_job, new_version_n = _check(person, k2)
    Worker(["llm"]).run(claim_until("llm", new_job))  # the fake judge answers every criterion it is asked
    with owner_engine().connect() as c:
        rows = dict(c.execute(text("select id, rubric_version from auto_checks where id in (:a, :b)"),
                              {"a": old_id, "b": new_id}).all())
        crit = c.execute(text("select criteria, status from auto_checks where id = :b"), {"b": new_id}).one()
    assert rows[old_id] == 1 and rows[new_id] == 2  # earlier results keep their version
    assert crit.status == "done" and "gaze_target" in {x["key"] for x in crit.criteria}


def test_score_with_a_recorded_judge_answer(person, fake):
    from studio.learning import evals
    sc = scene_12b(person)
    kid = keyframe(person, sc.project_id, sc.shot_id)
    with tenant_session(person.company_id) as db:
        r = evals.review_rubric(evals.live(db, KEY))
        media = db.execute(text("select media_id from keyframes where id = :k"), {"k": kid}).scalar()
    answer = {"criteria": [{"key": c["key"], "score": s, "note": "n", "failed_tiles": []}
                           for c, s in zip(r["criteria"], (0.9, 0.8, 0.6, 0.4, 1.0))], "notes": "ok"}
    fake.reply("evals.score", data=answer)
    got = evals.score(person.company_id, r, [media], label="Keyframe 12B v1")
    weights = [c["weight"] for c in r["criteria"]]
    expected = sum(w * s for w, s in zip(weights, (0.9, 0.8, 0.6, 0.4, 1.0))) / sum(weights)
    assert abs(got.score - expected) < 1e-3
    assert got.passed is (expected >= r["threshold"])  # no critical criterion is below 0.5
    assert fake.calls[-1].images and fake.calls[-1].schema["properties"]["criteria"]
    # a critical criterion below the line fails the output whatever the mean
    answer["criteria"][0]["score"] = 0.1
    fake.reply("evals.score", data=answer)
    assert evals.score(person.company_id, r, [media], label="Keyframe 12B v1").passed is False


def test_judge_agreement_41_of_50(person):
    p = person.project()
    with owner_engine().begin() as c:
        for i in range(50):
            sid = uuid.uuid4()
            passed = i % 2 == 0
            agree = i < 41
            human = ("approved" if passed else "rejected") if agree else ("rejected" if passed else "approved")
            c.execute(text("insert into auto_checks (company_id, project_id, subject_kind, subject_id, status, "
                           "rubric_key, rubric_version, passed, score) values (:c, :p, 'keyframe', :s, 'done', "
                           ":k, 1, :ok, 0.5)"), {"c": person.company_id, "p": p["id"], "s": sid, "k": KEY,
                                                 "ok": passed})
            c.execute(text("insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, "
                           "reason_code) values (:c, :p, 'keyframe', :s, :v, :r)"),
                      {"c": person.company_id, "p": p["id"], "s": sid, "v": human,
                       "r": "looks_at_lens" if human == "rejected" else None})
        # an output with a check but no verdict does not count
        c.execute(text("insert into auto_checks (company_id, project_id, subject_kind, subject_id, status, "
                       "rubric_key, rubric_version, passed) values (:c, :p, 'keyframe', :s, 'done', :k, 1, true)"),
                  {"c": person.company_id, "p": p["id"], "s": uuid.uuid4(), "k": KEY})
    d = person.client.get(f"/api/rubrics/{KEY}").json()
    assert d["agreement"] == {"outputs": 50, "agree": 41, "rate": 0.82}


def test_score_hooks_see_rubric_and_model(person, monkeypatch):
    from studio.learning import evals
    from studio.llm.fake import FAKE
    from studio.review import checks
    seen = []
    monkeypatch.setattr(evals, "SCORE_HOOKS", [lambda company_id, r, model: seen.append((company_id, r["key"], model))])
    r = checks.rubric("keyframe-basics")
    FAKE.reset()
    FAKE.reply("evals.score", data={"criteria": [{"key": c["key"], "score": 0.9, "note": "", "failed_tiles": []}
                                                 for c in r["criteria"]], "notes": ""})
    s = evals.score(person.company_id, r, [], label="a frame", model="fake:judge")
    assert s.model and seen == [(person.company_id, "keyframe-basics", s.model)]
    FAKE.reset()
