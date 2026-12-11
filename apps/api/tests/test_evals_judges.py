# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 4.1-4.4: the judge registry, blind label tasks, calibration figures and the promotion
acknowledgement for an uncalibrated judge. Eval runs and results are seeded directly; scoring goes through the
fake adapter, so no real model is called."""
import json
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member, uid
from studio import library
from studio.db import owner_engine, tenant_session
from studio.evals import calibration, judges
from studio.jobs.worker import Worker
from studio.learning import evals
from studio.library.loader import Judge
from studio.llm.fake import FAKE

RUBRIC = "keyframe-basics"
PROMPT = "keyframe.still"


def lib_rubric_id():
    return library.current().live_rubric_version(RUBRIC).id


@pytest.fixture
def env(person, monkeypatch):
    clear_queue()
    FAKE.reset()
    monkeypatch.setenv("STUDIO_JUDGE_MODEL", "judge-x")
    sc = scene_12b(person)
    yield sc
    FAKE.reset()


def seed_run(person, project_id, results, *, rubric_version_id=None, cand=None, live=None, won=None):
    """An eval run with results [(case_id, variant, passed, score, media_id)]."""
    rv = rubric_version_id or lib_rubric_id()
    with owner_engine().begin() as c:
        rid = c.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, candidate_version_id, live_version_id, "
            "rubric_version_id, eval_set_ref, status, cases, won, candidate_mean, live_mean, candidate_passed, "
            "live_passed, finished_at) values (:c, :p, :k, :cv, :lv, :rv, 'library:stills', 'done', :n, :w, "
            "0.9, 0.5, 1, 0, now()) returning id"),
            {"c": person.company_id, "p": project_id, "k": PROMPT, "cv": cand, "lv": live, "rv": rv,
             "n": len(results), "w": won}).scalar_one()
        for case, variant, passed, score, media in results:
            c.execute(text(
                "insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, passed, criteria) "
                "values (:c, :r, :k, :v, cast(:o as jsonb), :s, :p, cast(:cr as jsonb))"),
                {"c": person.company_id, "r": rid, "k": case, "v": variant, "o": json.dumps({"media_id": media}),
                 "s": score, "p": passed,
                 "cr": json.dumps([{"key": "gaze", "score": score}, {"key": "identity", "score": 0.9}])})
    return str(rid)


def company_rubric(person):
    v = person.client.get(f"/api/rubrics/{RUBRIC}").json()["versions"][-1]
    crit = [{k: c[k] for k in ("key", "name", "how", "weight", "critical")} for c in v["criteria"]]
    r = person.client.post(f"/api/rubrics/{RUBRIC}/versions", json={"criteria": crit, "pass_threshold": 0.7,
                                                                    "why": "Stricter threshold."})
    assert r.status_code == 201, r.text
    return r.json()


def shipped_judge(monkeypatch, rubric_version_id, model="judge-x"):
    lib = library.current()
    j = Judge(key=f"{RUBRIC}-v1", judge_model=model, judge_prompt_version=judges.JUDGE_PROMPT_VERSION,
              rubric_version_id=str(rubric_version_id), created_at="2026-12-11T00:00:00Z",
              calibration={"n": 60, "agreement": 0.9, "kappa": 0.78, "false_pass": 0.05, "date": "2026-12-01"})
    monkeypatch.setattr(lib, "judges", {j.key: j})
    return j


# --- 4.1 registry ---------------------------------------------------------------------------------------------

def test_company_rubric_scoring_makes_an_uncalibrated_judge_while_the_library_judge_keeps_its_figures(
        person, env, monkeypatch):
    shipped_judge(monkeypatch, lib_rubric_id())
    cv = company_rubric(person)
    with tenant_session(person.company_id) as db:
        r = evals.review_rubric(evals.find(db, RUBRIC, cv["id"]))
    evals.score(person.company_id, r, [], label="a still")
    evals.score(person.company_id, r, [], label="another still")
    rows = person.client.get("/api/judges").json()
    lib = next(x for x in rows if x["ref"] == f"{RUBRIC}-v1")
    assert lib["origin"] == "library" and lib["status"] == "calibrated" and lib["figures"]["kappa"] == 0.78
    assert lib["figures"]["source"] == "shipped"
    comp = next(x for x in rows if x["origin"] == "company")
    assert comp["rubric_version_id"] == cv["id"] and comp["status"] == "uncalibrated" and comp["uses"] == 2
    assert comp["judge_model"] == "judge-x" and comp["ref"].startswith("company:")
    d = person.client.get(f"/api/judges/{comp['ref']}").json()
    assert d["history"] == [] and d["figures"] is None
    assert person.client.get("/api/judges/company:nope").status_code == 404


# --- 4.2 label tasks ------------------------------------------------------------------------------------------

def make_task(person, n=6):
    r = person.client.post(f"/api/judges/{judge_ref(person)}/label-tasks", json={"n": n})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    with owner_engine().connect() as c:
        job = c.execute(text("select job_id from label_tasks where id = :t"), {"t": tid}).scalar()
    Worker(["llm"]).run(claim_until("llm", job))
    return tid


def judge_ref(person):
    with tenant_session(person.company_id) as db:
        k, label = RUBRIC, "1"
        return judges.record_use(db, person.company_id, model="judge-x", rubric_key=k,
                                 rubric_version_id=lib_rubric_id(), label=label)


def test_sampling_is_stratified_spends_nothing_and_next_hides_the_judge(person, env):
    seed_run(person, env.project_id, [(f"c{i}", "candidate", i % 3 == 0, 0.2 if i % 3 == 0 else 0.9, None)
                                      for i in range(12)])
    with owner_engine().connect() as c:
        calls_before = c.execute(text("select count(*) from model_calls")).scalar()
    tid = make_task(person, n=6)
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from model_calls")).scalar() == calls_before  # no spend
        passed = c.execute(text("select (judge_result->>'passed')::boolean from label_items where task_id = :t"),
                           {"t": tid}).scalars().all()
    assert len(passed) == 6 and passed.count(True) == 3 and passed.count(False) == 3
    t = person.client.get(f"/api/label-tasks/{tid}").json()
    assert t["status"] == "open" and t["items"] == 6 and t["labelled_by_me"] == 0
    r = person.client.get(f"/api/label-tasks/{tid}/next")
    assert r.status_code == 200
    body = r.text
    assert "judge" not in body and "score" not in body and "passed" not in body
    item = r.json()
    assert item["position"] == 1 and [c["key"] for c in item["criteria"]]
    again = person.client.get(f"/api/label-tasks/{tid}/next").json()
    assert again["item_id"] == item["item_id"]  # no skip: the same item until it is labelled
    url = f"/api/label-tasks/{tid}/items/{item['item_id']}/label"
    ok = person.client.post(url, json={"criteria": {"gaze": True}, "overall": True})
    assert ok.status_code == 201 and ok.json()["remaining"] == 5
    second = person.client.post(url, json={"criteria": {"gaze": False}, "overall": False})
    assert second.status_code == 409 and second.json()["error"] == "already_labelled"
    assert person.client.get(f"/api/label-tasks/{tid}/next").json()["position"] == 2


def test_a_judge_with_no_results_needs_a_scoring_run(person, env):
    tid = make_task(person, n=4)
    t = person.client.get(f"/api/label-tasks/{tid}").json()
    assert t["status"] == "needs_scoring" and "Run an eval" in t["detail"]
    assert person.client.get(f"/api/label-tasks/{tid}/next").status_code == 204


def test_label_items_are_scoped_to_projects_the_labeller_can_see(person, env):
    seed_run(person, env.project_id, [(f"c{i}", "candidate", i % 2 == 0, 0.8, None) for i in range(4)])
    tid = make_task(person, n=4)
    item = person.client.get(f"/api/label-tasks/{tid}/next").json()
    rev = new_member(person, "reviewer", "Rae Reviewer")
    assert rev.client.get(f"/api/label-tasks/{tid}/next").json()["item_id"] == item["item_id"]
    # on this project only as a client: the items are someone else's project now
    assert person.client.post(f"/api/projects/{env.project_id}/members",
                              json={"user_id": uid(rev), "role": "client"}).status_code == 201
    assert rev.client.get(f"/api/label-tasks/{tid}/next").status_code == 204
    r = rev.client.post(f"/api/label-tasks/{tid}/items/{item['item_id']}/label", json={"overall": True})
    assert r.status_code == 404
    client = new_member(person, "client", "Cleo Client")
    assert client.client.get(f"/api/label-tasks/{tid}/next").status_code == 403


# --- 4.3 calibration figures ----------------------------------------------------------------------------------

def test_figures_from_a_known_matrix():
    pairs = [(True, True)] * 7 + [(True, False)] * 2 + [(False, True)] * 2 + [(False, False)] * 29
    f = calibration.figures(pairs)
    assert f["n"] == 40 and round(f["kappa"], 2) == 0.71 and round(f["false_pass"], 2) == 0.06
    assert f["intervals"]["kappa"][0] < f["kappa"] < f["intervals"]["kappa"][1]
    lo, hi = f["intervals"]["false_pass"]
    assert lo < f["false_pass"] < hi
    bar = dict(calibration.DEFAULTS)
    assert calibration.status(f, bar) == "calibrated"
    assert calibration.status(calibration.figures(pairs[:12]), bar) == "provisional"
    assert calibration.majority([True, False]) is None and calibration.majority([True, True, False]) is True


def test_forty_labels_calibrate_the_judge_and_twelve_stay_provisional(person, env):
    matrix = [(True, True)] * 7 + [(True, False)] * 2 + [(False, True)] * 2 + [(False, False)] * 29
    seed_run(person, env.project_id, [(f"c{i}", "candidate", j, 0.9 if j else 0.2, None)
                                      for i, (j, _) in enumerate(matrix)])
    tid = make_task(person, n=40)
    with owner_engine().connect() as c:
        items = c.execute(text("select id, (judge_result->>'passed')::boolean from label_items where task_id = :t "
                               "order by position"), {"t": tid}).all()
    truth = {True: [h for j, h in matrix if j], False: [h for j, h in matrix if not j]}
    ref = judge_ref(person)
    results = []
    for n, (iid, jp) in enumerate(items, 1):
        r = person.client.post(f"/api/label-tasks/{tid}/items/{iid}/label",
                               json={"criteria": {}, "overall": truth[jp].pop()})
        assert r.status_code == 201, r.text
        results.append(r.json()["calibration"])
        if n == 12:
            assert results[-1]["status"] == "provisional"
    j = next(x for x in person.client.get("/api/judges").json() if x["ref"] == ref)
    assert j["status"] == "calibrated" and j["figures"]["n"] == 40
    assert round(j["figures"]["kappa"], 2) == 0.71 and round(j["figures"]["false_pass"], 2) == 0.06
    hist = person.client.get(f"/api/judges/{ref}").json()["history"]
    assert len(hist) == 40 and hist[-1]["status"] == "provisional"


def test_eval_settings_raise_the_bar(person, env):
    assert person.client.get("/api/eval-settings").json()["kappa_min"] == 0.6
    r = person.client.put("/api/eval-settings", json={"kappa_min": 0.8, "false_pass_max": 0.05, "min_labels": 10,
                                                      "arena_min_votes": 20, "arena_min_voters": 2})
    assert r.status_code == 200 and r.json()["kappa_min"] == 0.8
    pairs = [(True, True)] * 7 + [(True, False)] * 2 + [(False, True)] * 2 + [(False, False)] * 29
    with tenant_session(person.company_id) as db:
        assert calibration.status(calibration.figures(pairs), calibration.settings(db)) == "failed"


# --- 4.4 promotion acknowledgement ----------------------------------------------------------------------------

def test_promoting_on_an_uncalibrated_judge_needs_an_acknowledgement(person, env):
    r = person.client.post(f"/api/prompts/{PROMPT}/versions",
                           json={"text": "{{style}}. {{subject}} {{action}}, never into the lens.", "why": "Gaze."})
    assert r.status_code == 201, r.text
    cand = r.json()["id"]
    live = next(v for v in person.client.get(f"/api/prompts/{PROMPT}").json()["versions"] if v["status"] == "live")
    seed_run(person, env.project_id, [("c1", "candidate", True, 0.9, None)], cand=cand, live=live["id"], won=True)
    url = f"/api/prompts/{PROMPT}/versions/{cand}/promote"
    r = person.client.post(url, json={})
    assert r.status_code == 409 and r.json()["error"] == "uncalibrated_judge"
    assert "judge-x" in r.json()["detail"] and "company:" in r.json()["detail"]
    r = person.client.post(url, json={"uncalibrated_ack": True})
    assert r.status_code == 200, r.text
    with owner_engine().connect() as c:
        ev = c.execute(text("select evidence from prompt_promotions where prompt_key = :k and kind = 'promote' "
                            "order by promoted_at desc limit 1"), {"k": PROMPT}).scalar()
    assert ev["uncalibrated_ack"]["by"] == uid(person) and ev["judge_status"] == "uncalibrated"


def test_a_calibrated_judge_promotes_without_acknowledgement(person, env, monkeypatch):
    shipped_judge(monkeypatch, lib_rubric_id())
    r = person.client.post(f"/api/prompts/{PROMPT}/versions",
                           json={"text": "{{style}}. {{subject}} {{action}}, eyes off the lens.", "why": "Gaze."})
    cand = r.json()["id"]
    live = next(v for v in person.client.get(f"/api/prompts/{PROMPT}").json()["versions"] if v["status"] == "live")
    seed_run(person, env.project_id, [("c1", "candidate", True, 0.9, None)], cand=cand, live=live["id"], won=True)
    r = person.client.post(f"/api/prompts/{PROMPT}/versions/{cand}/promote", json={})
    assert r.status_code == 200, r.text


_ = uuid


def test_a_lead_who_sees_no_project_cannot_sample(person, env):
    seed_run(person, env.project_id, [(f"c{i}", "candidate", i % 2 == 0, 0.8, None) for i in range(4)])
    ref = judge_ref(person)
    dirx = new_member(person, "director", "Dee Director")
    assert person.client.post(f"/api/projects/{env.project_id}/members",
                              json={"user_id": uid(dirx), "role": "client"}).status_code == 201
    r = dirx.client.post(f"/api/judges/{ref}/label-tasks", json={"n": 4})
    assert r.status_code == 403 and r.json()["error"] == "no_projects"
    with tenant_session(person.company_id) as db:
        from studio.evals import labels
        task = {"sample": {"project_ids": []}, "rubric_version_id": lib_rubric_id()}
        assert labels._candidates(db, task) == []
