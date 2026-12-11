# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 3.1-3.3: variant runs on the mock provider, the budget stop, monitors with a frozen clock,
drift by paired bootstrap, and project scoping of runs and monitors."""
import datetime as dt
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member, uid
from studio.db import owner_engine
from studio.evals import drift, monitors
from studio.generation.providers import registry
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE

KEY = "keyframe.still"
VARS = {"style": "Photoreal film still", "framing": "Close-up", "subject": "Nell", "action": "raises the lamp",
        "gaze": "the window", "setting": "A lighthouse at night", "light": "Lamp light from the left"}
CANDIDATE = ("{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}} to one side, never into the lens. "
             "{{setting}}. {{light}}.")
CRIT = ["gaze", "identity", "outfit", "prop_count", "scale"]


@pytest.fixture
def env(person):
    clear_queue()
    FAKE.reset()
    registry.reset()
    sc = scene_12b(person)
    r = person.client.post(f"/api/prompts/{KEY}/versions", json={"text": CANDIDATE, "why": "Name the target."})
    assert r.status_code == 201, r.text
    sid = person.client.post("/api/eval-sets", json={"name": "close-ups", "prompt_key": KEY,
                                                    "rubric_key": "keyframe-basics"}).json()["id"]
    for i in range(3):
        r = person.client.post(f"/api/eval-sets/{sid}/cases", json={
            "variables": {**VARS, "subject": f"Nell {i}"}, "inputs": {"seed": 10 + i, "width": 64, "height": 64}})
        assert r.status_code == 201, r.text
    yield {"sc": sc, "candidate": r and person.client.get(f"/api/prompts/{KEY}").json(), "set": sid}
    registry.reset()
    FAKE.reset()


def _versions(person):
    vs = person.client.get(f"/api/prompts/{KEY}").json()["versions"]
    live = next(v for v in vs if v["status"] == "live")
    cand = next(v for v in vs if v["status"] != "live")
    return live, cand


def _judge(monkeypatch, by_variant, cost=None):
    """evals.score answers by the variant named in the judge's label."""
    orig = FAKE.complete

    def complete(req, stream):
        if req.feature == "evals.score":
            s = next(v for k, v in by_variant.items() if f"({k})" in req.prompt)
            FAKE.reply("evals.score", data={"criteria": [{"key": k, "score": s, "note": "", "failed_tiles": []}
                                                         for k in CRIT], "notes": ""}, cost_usd=cost)
        return orig(req, stream)
    monkeypatch.setattr(FAKE, "complete", complete)


def _drain(person, quote_id):
    for job_id, _s, _ in jobs_of_quote(person, quote_id):
        Worker(["gen"]).run(claim_until("gen", job_id))
    with owner_engine().connect() as c:
        job = c.execute(text("select job_id from eval_runs where quote_id = :q"), {"q": quote_id}).scalar()
    assert job is not None
    Worker(["llm"]).run(claim_until("llm", job))


def _three(person, env, **params):
    live, cand = _versions(person)
    return person.client.post("/api/evals/quote", json={
        "prompt_key": KEY, "eval_set": env["set"], "project_id": env["sc"].project_id, "model_id": "mock:image",
        "variants": [{"key": "A", "prompt_version_id": live["id"], "model": "mock:image"},
                     {"key": "B", "prompt_version_id": cand["id"], "model": "mock:image"},
                     {"key": "C", "prompt_version_id": cand["id"], "model": "mock:image"}],
        "params": params or None})


def test_three_variants_are_scored_side_by_side(person, env, monkeypatch):
    r = _three(person, env)
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["outputs"] == 9 and [v["key"] for v in q["variants"]] == ["A", "B", "C"]
    assert all(v["outputs"] == 3 and v["judge_usd"] == "0.03" for v in q["variants"])
    run = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert run.status_code == 201, run.text
    _judge(monkeypatch, {"A": 0.6, "B": 0.9, "C": 0.75})
    _drain(person, q["quote_id"])
    got = person.client.get(f"/api/evals/runs/{run.json()['id']}").json()
    assert got["status"] == "done" and got["mode"] == "variants"
    means = {v["key"]: v["mean"] for v in got["variants"]}
    assert means == {"A": 0.6, "B": 0.9, "C": 0.75}
    assert all(v["scored"] == 3 and v["cost_usd"] is not None for v in got["variants"])
    assert len(got["results"]) == 9


def test_no_approval_is_409_naming_the_quote(person, env):
    q = _three(person, env, mock_price_usd=0.05).json()
    assert q["paid"] is True
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 409 and r.json()["error"] == "quote_required" and q["quote_id"] in r.json()["detail"]
    assert jobs_of_quote(person, q["quote_id"]) == []


def test_a_quote_below_actual_cost_stops_on_budget_and_keeps_results(person, env, monkeypatch):
    q = _three(person, env).json()  # free generation; judges quoted at $0.01 each, $0.09 in all
    rid = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    _judge(monkeypatch, {"A": 0.6, "B": 0.9, "C": 0.75}, cost=0.05)  # each judge call really costs $0.05
    _drain(person, q["quote_id"])
    got = person.client.get(f"/api/evals/runs/{rid}").json()
    assert got["status"] == "stopped" and got["stopped_reason"] == "budget"
    assert 0 < len(got["results"]) < 9  # what was scored before the stop is kept


def test_variant_runs_are_scoped_to_visible_projects(person, env, monkeypatch):
    q = _three(person, env).json()
    rid = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    artist = new_member(person, "artist", "Ari Artist")
    assert person.client.post(f"/api/projects/{env['sc'].project_id}/members",
                              json={"user_id": uid(artist), "role": "client"}).status_code == 201
    assert rid not in {x["id"] for x in artist.client.get("/api/evals/runs").json()}
    assert artist.client.get(f"/api/evals/runs/{rid}").status_code == 404
    assert rid in {x["id"] for x in person.client.get("/api/evals/runs").json()}


# --- monitors (3.2) ---------------------------------------------------------------------------------------

class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock(dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.UTC))
    monkeypatch.setattr(monitors, "now", c)
    return c


def _monitor_jobs(person, mid, state="queued"):
    with owner_engine().connect() as c:
        return c.execute(text("select id, run_after from jobs where kind = 'evals.monitor' and state = :s "
                              "and input->>'monitor_id' = :m order by run_after"),
                         {"s": state, "m": mid}).all()


def _tick(person, mid):
    jobs = _monitor_jobs(person, mid)
    assert jobs, "no monitor check queued"
    with owner_engine().begin() as c:  # the frozen clock decides; let the worker claim it now
        c.execute(text("update jobs set run_after = now() where id = :j"), {"j": jobs[0][0]})
    Worker(["llm"]).run(claim_until("llm", jobs[0][0]))


def _create(person, env, budget=1.0, approve=True, **params):
    return person.client.post("/api/evals/monitors", json={
        "prompt_key": KEY, "eval_set": env["set"], "project_id": env["sc"].project_id, "model": "mock:image",
        "cadence": "weekly", "monthly_budget_usd": budget, "approve": approve})


def test_monitor_needs_a_yes_and_records_the_standing_approval(person, env, clock):
    q = person.client.post("/api/evals/monitors/quote", json={
        "prompt_key": KEY, "eval_set": env["set"], "project_id": env["sc"].project_id, "model": "mock:image",
        "cadence": "weekly"}).json()
    assert q["run_usd"] == "0.03" and q["runs_per_month"] == 5 and q["month_usd"] == "0.15"
    r = _create(person, env, approve=False)
    assert r.status_code == 409 and r.json()["error"] == "approval_required"
    m = _create(person, env).json()
    assert m["approved_by"] == uid(person) and m["status"] == "active" and m["cadence"] == "weekly"


def test_weekly_runs_enqueue_and_a_spent_month_waits_for_budget(person, env, clock, monkeypatch):
    _judge(monkeypatch, {"monitor": 0.8})
    monkeypatch.setattr(monitors, "_variants", lambda model: [{"model": model, "monitor": True, "key": "monitor"}])
    m = _create(person, env, budget=0.05).json()  # one run is $0.03: one fits, a second does not
    _tick(person, m["id"])
    got = person.client.get(f"/api/evals/monitors/{m['id']}").json()
    assert len(got["runs"]) == 1 and got["status"] == "active"
    nxt = _monitor_jobs(person, m["id"])
    assert len(nxt) == 1 and nxt[0][1] == clock.t + dt.timedelta(days=7)  # next week, via run_after
    clock.t += dt.timedelta(days=7)
    _tick(person, m["id"])
    got = person.client.get(f"/api/evals/monitors/{m['id']}").json()
    assert got["status"] == "waiting_budget" and len(got["runs"]) == 1  # skipped: the month is spent
    assert len(_monitor_jobs(person, m["id"])) == 1  # still checks again next week


def test_pause_stops_enqueueing_and_resume_starts_again(person, env, clock):
    m = _create(person, env).json()
    r = person.client.patch(f"/api/evals/monitors/{m['id']}", json={"status": "paused"})
    assert r.status_code == 200 and r.json()["status"] == "paused"
    _tick(person, m["id"])
    assert _monitor_jobs(person, m["id"]) == []  # a paused monitor queues nothing more
    assert person.client.get(f"/api/evals/monitors/{m['id']}").json()["runs"] == []
    r = person.client.patch(f"/api/evals/monitors/{m['id']}", json={"status": "active"})
    assert r.json()["status"] == "active" and len(_monitor_jobs(person, m["id"])) == 1


def test_monitors_are_scoped_to_visible_projects(person, env, clock):
    m = _create(person, env).json()
    artist = new_member(person, "artist", "Ari Artist")
    assert person.client.post(f"/api/projects/{env['sc'].project_id}/members",
                              json={"user_id": uid(artist), "role": "client"}).status_code == 201
    assert artist.client.get("/api/evals/monitors").json() == []
    assert artist.client.get(f"/api/evals/monitors/{m['id']}").status_code == 404


# --- drift (3.3) ------------------------------------------------------------------------------------------

def test_scores_ten_points_lower_on_the_same_cases_are_drift():
    base = {f"c{i}": 0.80 + (i % 3) * 0.02 for i in range(12)}
    now = {k: v - 0.10 for k, v in base.items()}
    assert drift.check(now, base, 0.02)["drift"] is True


def test_noise_within_tolerance_is_not_drift():
    base = {f"c{i}": 0.80 + (i % 3) * 0.02 for i in range(12)}
    now = {k: v + (0.01 if i % 2 else -0.01) for i, (k, v) in enumerate(base.items())}
    assert drift.check(now, base, 0.02)["drift"] is False


def test_a_drifting_monitor_run_flags_the_monitor_and_notifies_leads(person, env, clock):
    m = _create(person, env).json()
    with owner_engine().begin() as c:
        def run(scores):
            rid = c.execute(text(
                "insert into eval_runs (company_id, project_id, prompt_key, rubric_version_id, eval_set_ref, status, "
                "mode, monitor_id) values (:c, :p, :k, :r, :s, 'done', 'monitor', :m) returning id"),
                {"c": person.company_id, "p": env["sc"].project_id, "k": KEY, "r": m["rubric_version_id"],
                 "s": env["set"], "m": m["id"]}).scalar_one()
            for i, s in enumerate(scores):
                c.execute(text("insert into eval_results (company_id, run_id, case_id, variant, score, passed) "
                               "values (:c, :r, :k, 'monitor', :s, true)"),
                          {"c": person.company_id, "r": rid, "k": str(uuid.UUID(int=i + 1)), "s": s})
            return str(rid)
        base = run([0.85, 0.80, 0.82, 0.88, 0.84, 0.81])
        worse = run([0.74, 0.71, 0.72, 0.77, 0.73, 0.70])
    monitors.after_run(person.company_id, m["id"], base)
    monitors.after_run(person.company_id, m["id"], worse)
    got = person.client.get(f"/api/evals/monitors/{m['id']}").json()
    assert got["baseline_run_id"] == base and got["drift_at"] and got["drift"]["drift"] is True
    with owner_engine().connect() as c:
        texts = c.execute(text("select text from notifications where kind = 'evals.drift' and user_id = :u"),
                          {"u": uid(person)}).scalars().all()
    assert texts and KEY in texts[0]


def test_a_demoted_approver_pauses_the_monitor_instead_of_spending(person, env, clock):
    director = new_member(person, "director", "Dee Director")
    r = director.client.post("/api/evals/monitors", json={
        "prompt_key": KEY, "eval_set": env["set"], "project_id": env["sc"].project_id, "model": "mock:image",
        "cadence": "weekly", "monthly_budget_usd": 1.0, "approve": True})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    with owner_engine().begin() as c:  # the director becomes a reviewer: no generation rights any more
        c.execute(text("update memberships set role = 'reviewer' where user_id = :u"), {"u": uid(director)})
    _tick(person, mid)
    got = person.client.get(f"/api/evals/monitors/{mid}").json()
    assert got["status"] == "paused" and got["runs"] == [] and _monitor_jobs(person, mid) == []
    with owner_engine().connect() as c:
        n = c.execute(text("select text from notifications where kind = 'evals.monitor_paused' and user_id = :u"),
                      {"u": uid(director)}).scalars().all()
    assert n and "generation" in n[0]
    # resuming is a new approval by whoever resumes it, checked like the first
    r = person.client.patch(f"/api/evals/monitors/{mid}", json={"status": "active"})
    assert r.status_code == 200 and r.json()["approved_by"] == uid(person)


def test_the_worker_finds_the_evals_job_handlers():
    import subprocess
    import sys
    code = ("from studio.jobs import registry; h = registry.load_handlers(); "
            "print(all(k in h for k in ('evals.variants', 'evals.monitor')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)  # a fresh process: no
    assert out.stdout.strip() == "True", out.stderr  # module imported by the app or the tests beforehand
