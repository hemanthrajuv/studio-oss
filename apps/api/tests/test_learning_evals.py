# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 6.2-6.4: eval sets and cases, quotes before a run, and the eval run on the mock provider."""
import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member, uid
from studio.db import owner_engine
from studio.generation.providers import registry
from studio.jobs.worker import Worker
from studio.learning import evalruns
from studio.llm.fake import FAKE
from videotakehelpers import keyframe

ACK = {"uncalibrated_ack": True}  # evals-and-arena: promoting on an uncalibrated judge needs the acknowledgement

KEY = "keyframe.still"
VARS = {"style": "Photoreal film still", "framing": "Close-up", "subject": "Nell", "action": "raises the lamp",
        "gaze": "the window", "setting": "A lighthouse at night", "light": "Lamp light from the left"}
CANDIDATE = ("{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}} to one side, never into the lens. "
             "{{setting}}. {{light}}.")


@pytest.fixture
def env(person):
    clear_queue()
    FAKE.reset()
    registry.reset()
    sc = scene_12b(person)
    r = person.client.post(f"/api/prompts/{KEY}/versions", json={"text": CANDIDATE, "why": "Name the target."})
    assert r.status_code == 201, r.text
    yield {"sc": sc, "candidate": r.json()["id"]}
    registry.reset()
    FAKE.reset()


def new_set(person, name="close-ups"):
    r = person.client.post("/api/eval-sets", json={"name": name, "prompt_key": KEY, "rubric_key": "keyframe-basics"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_cases(person, set_id, n):
    for i in range(n):
        r = person.client.post(f"/api/eval-sets/{set_id}/cases",
                               json={"variables": {**VARS, "subject": f"Nell {i}"}, "inputs": {"seed": 10 + i,
                                                                                             "width": 64,
                                                                                             "height": 64}})
        assert r.status_code == 201, r.text


def test_save_a_rejected_take_as_a_case_and_library_sets_are_read_only(person, env):
    sc = env["sc"]
    kid = keyframe(person, sc.project_id, sc.shot_id)
    r = person.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "rejected", "reason": "looks_at_lens"})
    assert r.status_code == 201
    sid = new_set(person)
    r = person.client.post(f"/api/eval-sets/{sid}/cases", json={"from_kind": "keyframe", "from_id": kid,
                                                                "variables": VARS})
    assert r.status_code == 201, r.text
    case = r.json()
    assert case["human_verdict"] == "rejected" and case["from"] == {"kind": "keyframe", "id": kid}
    assert case["inputs"]["variables"] == VARS and case["inputs"]["seed"] == 101
    assert case["inputs"]["lineage"]["prompt_typed"] == "Nell lifts the lamp"
    sets = person.client.get("/api/eval-sets").json()
    assert next(s for s in sets if s["id"] == sid)["cases"] == 1
    r = person.client.post("/api/eval-sets/library:gaze-close-ups/cases", json={"variables": VARS})
    assert r.status_code == 409 and r.json()["error"] == "library_read_only"


def quote(person, env, set_id, **extra):
    return person.client.post("/api/evals/quote", json={
        "prompt_key": KEY, "candidate_version_id": env["candidate"], "eval_set": set_id,
        "project_id": env["sc"].project_id, "model_id": "mock:image", **extra})


def test_paid_run_needs_an_approved_quote(person, env):
    sid = new_set(person)
    add_cases(person, sid, 2)
    r = quote(person, env, sid, params={"mock_price_usd": 0.05})
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["paid"] is True and q["outputs"] == 4 and q["generation_usd"].startswith("0.2")
    assert q["judge_usd"] == "0.04"
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 409 and r.json()["error"] == "quote_required" and q["quote_id"] in r.json()["detail"]
    assert jobs_of_quote(person, q["quote_id"]) == []  # nothing ran
    # the usual yes on the quote starts it, and the run is then found by its quote
    r = person.client.post(f"/api/quotes/{q['quote_id']}/accept", json={"acknowledged": []})
    assert r.status_code == 200, r.text
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201 and r.json()["status"] == "running" and r.json()["cases"] == 2


def _run_all(person, quote_id):
    for job_id, _state, _ in jobs_of_quote(person, quote_id):
        Worker(["gen"]).run(claim_until("gen", job_id))
    with owner_engine().connect() as c:
        job = c.execute(text("select job_id from eval_runs where quote_id = :q"), {"q": quote_id}).scalar()
    assert job is not None  # queued when the last output was stored
    Worker(["llm"]).run(claim_until("llm", job))


def _judge(monkeypatch, scores):
    """A fake judge: each evals.score call answers the next score on every keyframe-basics criterion.
    Results are judged per case as candidate then live (case order is the case ids' order)."""
    keys = ["gaze", "identity", "outfit", "prop_count", "scale"]
    queue, orig = list(scores), FAKE.complete

    def complete(req, stream):
        if req.feature == "evals.score":
            s = queue.pop(0)
            FAKE.reply("evals.score", data={"criteria": [{"key": k, "score": s, "note": "", "failed_tiles": []}
                                                         for k in keys], "notes": ""})
        return orig(req, stream)
    monkeypatch.setattr(FAKE, "complete", complete)


def test_local_quote_shows_gpu_time_and_runs_after_yes(person, env, monkeypatch):
    sid = new_set(person)
    add_cases(person, sid, 2)
    q = quote(person, env, sid).json()
    assert q["paid"] is False and q["generation_usd"].startswith("0") and float(q["gpu_seconds"]) > 0
    assert jobs_of_quote(person, q["quote_id"]) == []  # a free quote still waits for the yes
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201, r.text
    run = r.json()
    assert len(jobs_of_quote(person, q["quote_id"])) == 4
    # results are judged in (case, variant) order: case 1 candidate, case 1 live, case 2 candidate, case 2 live
    _judge(monkeypatch, [0.9, 0.6, 0.8, 0.65])
    _run_all(person, q["quote_id"])
    got = person.client.get(f"/api/evals/runs/{run['id']}").json()
    assert got["status"] == "done" and got["won"] is True
    assert got["candidate_passed"] == 2 and got["live_passed"] == 0  # live is below the 0.7 pass line
    assert got["candidate_mean"] > got["live_mean"] and set(got["by_criterion"]) >= {"gaze", "identity"}
    assert got["trace_id"] and len(got["results"]) == 4 and all(x["media_id"] for x in got["results"])
    # the won run makes the candidate promotable (4.3)
    r = person.client.post(f"/api/prompts/{KEY}/versions/{env['candidate']}/promote", json=ACK)
    assert r.status_code == 200, r.text
    # traced and charged like any run: generation spans, judge llm spans
    with owner_engine().connect() as c:
        kinds = c.execute(text("select kind from trace_spans where trace_id = :t"), {"t": got["trace_id"]}).scalars().all()
    assert kinds.count("llm") == 4


def test_higher_mean_but_fewer_passes_loses():
    assert evalruns.won(0.81, 0.74, 8, 9) is False
    assert evalruns.won(0.81, 0.74, 9, 9) is True
    assert evalruns.won(0.74, 0.74, 9, 8) is False


def test_lost_run_cannot_promote(person, env, monkeypatch):
    sid = new_set(person)
    add_cases(person, sid, 2)
    q = quote(person, env, sid).json()
    person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    # candidate 0.99 and 0.6 (mean 0.795, one pass); live 0.75 twice (mean 0.75, two passes) → lost
    _judge(monkeypatch, [0.99, 0.75, 0.6, 0.75])
    _run_all(person, q["quote_id"])
    run = person.client.get("/api/evals/runs").json()[0]
    assert run["won"] is False and run["candidate_mean"] > run["live_mean"]
    assert run["candidate_passed"] < run["live_passed"]
    r = person.client.post(f"/api/prompts/{KEY}/versions/{env['candidate']}/promote")
    assert r.status_code == 409 and r.json()["error"] == "eval_required"


def test_cases_that_cannot_fill_the_prompt_are_named(person, env):
    sid = new_set(person)
    person.client.post(f"/api/eval-sets/{sid}/cases", json={"variables": {"style": "x"}})
    r = quote(person, env, sid)
    assert r.status_code == 422 and r.json()["error"] == "case_cannot_render" and "Case 1" in r.json()["detail"]


def test_runs_are_scoped_to_the_workspace(person, env, other):
    sid = new_set(person)
    add_cases(person, sid, 1)
    q = quote(person, env, sid).json()
    assert other.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).status_code == 404
    run = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()
    assert person.client.get(f"/api/evals/runs/{run['id']}").status_code == 200
    assert other.client.get(f"/api/evals/runs/{run['id']}").status_code == 404
    assert other.client.get("/api/evals/runs").json() == []
    assert run["id"] in {r["id"] for r in person.client.get("/api/evals/runs").json()}


def _hidden_and_shown_runs(person, env):
    """A run on the film project (where the artist is only a client) and one on a project the artist sees."""
    sid = new_set(person)
    add_cases(person, sid, 1)
    q = quote(person, env, sid).json()
    hidden = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    b = person.project()
    with owner_engine().begin() as c:
        shown = c.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, candidate_version_id, live_version_id, "
            "rubric_version_id, eval_set_ref, status) values (:c, :p, :k, :v, :v, :v, 'x', 'done') returning id"),
            {"c": person.company_id, "p": b["id"], "k": KEY, "v": env["candidate"]}).scalar_one()
    artist = new_member(person, "artist", "Ari Artist")
    r = person.client.post(f"/api/projects/{env['sc'].project_id}/members",
                           json={"user_id": uid(artist), "role": "client"})
    assert r.status_code == 201, r.text
    return artist, hidden, str(shown)


def test_run_list_shows_only_projects_the_caller_may_see(person, env):
    artist, hidden, shown = _hidden_and_shown_runs(person, env)
    r = artist.client.get("/api/evals/runs")
    assert r.status_code == 200
    ids = {x["id"] for x in r.json()}
    assert shown in ids and hidden not in ids
    assert {hidden, shown} <= {x["id"] for x in person.client.get("/api/evals/runs").json()}


def test_run_outside_the_callers_projects_is_404(person, env):
    artist, hidden, shown = _hidden_and_shown_runs(person, env)
    assert artist.client.get(f"/api/evals/runs/{hidden}").status_code == 404
    assert artist.client.get(f"/api/evals/runs/{shown}").status_code == 200
    assert person.client.get(f"/api/evals/runs/{hidden}").status_code == 200


def test_cases_from_unseen_projects_are_not_shown_counted_or_run(person, env):
    sc = env["sc"]
    kid = keyframe(person, sc.project_id, sc.shot_id)
    person.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "rejected", "reason": "looks_at_lens"})
    sid = new_set(person)
    assert person.client.post(f"/api/eval-sets/{sid}/cases", json={"from_kind": "keyframe", "from_id": kid,
                                                                    "variables": {**VARS, "subject": "Secret A"}}
                              ).status_code == 201
    add_cases(person, sid, 1)  # typed by hand: the workspace's
    director = new_member(person, "director", "Dee Director")
    assert person.client.post(f"/api/projects/{sc.project_id}/members",
                              json={"user_id": uid(director), "role": "client"}).status_code == 201
    got = director.client.get(f"/api/eval-sets/{sid}").json()
    assert len(got["cases"]) == 1 and got["cases"][0]["from"] is None and "Secret A" not in str(got)
    assert next(s for s in director.client.get("/api/eval-sets").json() if s["id"] == sid)["cases"] == 1
    assert len(person.client.get(f"/api/eval-sets/{sid}").json()["cases"]) == 2
    b = person.project()
    r = director.client.post("/api/evals/quote", json={
        "prompt_key": KEY, "candidate_version_id": env["candidate"], "eval_set": sid, "project_id": b["id"],
        "model_id": "mock:image"})
    assert r.status_code == 201, r.text
    assert r.json()["cases"] == 1 and r.json()["outputs"] == 2


# ---- hooks for evals-and-arena variant and monitor runs -------------------------------------------------

def test_variant_quotes_go_to_the_registered_hook(person, env, monkeypatch):
    sid = new_set(person)
    add_cases(person, sid, 1)
    base = {"prompt_key": KEY, "eval_set": sid, "project_id": env["sc"].project_id}
    monkeypatch.setattr(evalruns, "VARIANT_QUOTE", [])  # evals-and-arena registers one at import
    r = person.client.post("/api/evals/quote", json={**base, "variants": [{"version": "6", "model": "mock:image"}]})
    assert r.status_code == 422 and r.json()["error"] == "variants_unavailable"
    r = person.client.post("/api/evals/quote", json=base)
    assert r.status_code == 422 and r.json()["error"] == "candidate_required"
    got = []

    def hook(db, auth, **kw):
        got.append(kw)
        if kw["variants"][0].get("model") == "bad":
            raise evalruns.Refused("bad_variant", "No such model.", 422)
        return {"quote_id": "q-variants", "variants": len(kw["variants"])}
    monkeypatch.setattr(evalruns, "VARIANT_QUOTE", [hook])
    r = person.client.post("/api/evals/quote", json={**base, "variants": [{"version": "6"}, {"model": "m"}]})
    assert r.status_code == 201 and r.json() == {"quote_id": "q-variants", "variants": 2}
    assert got[0]["set_ref"] == sid and str(got[0]["project_id"]) == env["sc"].project_id
    r = person.client.post("/api/evals/quote", json={**base, "variants": [{"model": "bad"}]})
    assert r.status_code == 422 and r.json()["error"] == "bad_variant"


def test_start_and_run_out_delegate_by_purpose_and_mode_after_scoping(person, env, monkeypatch):
    sid = new_set(person)
    add_cases(person, sid, 1)
    q = quote(person, env, sid).json()
    with owner_engine().begin() as c:  # pretend evals-and-arena made it
        c.execute(text("update quotes set purpose = 'eval_variants' where id = :q"), {"q": q["quote_id"]})
    monkeypatch.setattr(evalruns, "START_BY_PURPOSE", {})  # evals-and-arena registers eval_variants at import
    assert person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).status_code == 404
    monkeypatch.setattr(evalruns, "START_BY_PURPOSE",
                        {"eval_variants": lambda db, auth, quote_id: {"id": "started", "quote_id": str(quote_id)}})
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201 and r.json() == {"id": "started", "quote_id": q["quote_id"]}

    with owner_engine().begin() as c:
        rid = str(c.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, rubric_version_id, eval_set_ref, mode, status) "
            "values (:c, :p, :k, :v, :s, 'variants', 'running') returning id"),
            {"c": person.company_id, "p": env["sc"].project_id, "k": KEY, "v": env["candidate"], "s": sid}).scalar_one())
    monkeypatch.setattr(evalruns, "RUN_OUT_BY_MODE", {"variants": lambda db, run_id: {"id": str(run_id), "mode": "variants",
                                                                                        "arms": 3}})
    assert person.client.get(f"/api/evals/runs/{rid}").json() == {"id": rid, "mode": "variants", "arms": 3}
    assert {"id": rid, "mode": "variants", "arms": 3} in person.client.get("/api/evals/runs").json()

    director = new_member(person, "director", "Dee Director")  # only a client on the film project
    assert person.client.post(f"/api/projects/{env['sc'].project_id}/members",
                              json={"user_id": uid(director), "role": "client"}).status_code == 201
    assert director.client.get(f"/api/evals/runs/{rid}").status_code == 404
    assert director.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).status_code == 404


def test_producers_read_eval_sets_but_only_directors_write_them(person, env):
    sid = new_set(person)
    add_cases(person, sid, 1)
    prod = new_member(person, "producer", "Pat Producer")
    assert any(x["id"] == sid for x in prod.client.get("/api/eval-sets").json())
    assert prod.client.get(f"/api/eval-sets/{sid}").status_code == 200
    assert prod.client.post("/api/eval-sets", json={"name": "Mine"}).status_code == 403
    editor = new_member(person, "editor", "Ed Editor")
    assert editor.client.get("/api/eval-sets").status_code == 403
