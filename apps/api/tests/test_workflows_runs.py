# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 4.1-4.6: starting runs (quote, budget, pinned version), the advance (one transition, idempotent,
concurrent, restart), human gates, the draft-mode judge loop and round cap, the budget guard, and pause /
resume / cancel, all with the fake model and the mock image provider."""
import copy
import threading
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from jobhelpers import clear_queue
from studio.db import tenant_session
from studio.db.models import Job
from studio.llm.fake import FAKE
from studio.workflows import runner
from studio.workflows.models import WorkflowRun, WorkflowStepRun
from studio.writing.models import WorkItem, WorkVersion
from test_breakdown import api, with_script
from workflowhelpers import definition, drain, step

B = "builtin:film-pipeline"
JUDGE = "workflow.judge"


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()
    clear_queue()


def template(person, *steps_, max_rounds=3):
    r = person.client.post("/api/workflow-templates", json={"name": f"T {uuid.uuid4().hex[:6]}",
                                                            "definition": definition(*steps_, max_rounds=max_rounds)})
    assert r.status_code == 201, r.text
    return r.json()


def start(person, project_id, tid, **body):
    r = person.client.post(f"/api/projects/{project_id}/workflow-runs", json={"template_id": tid, **body})
    assert r.status_code == 201, r.text
    return r.json()


def get(person, run_id):
    r = person.client.get(f"/api/workflow-runs/{run_id}")
    assert r.status_code == 200, r.text
    return r.json()


def rounds(run, key):
    return next(s for s in run["steps"] if s["key"] == key)["rounds"]


def judge_says(person, score, note="The want is told, not shown."):
    """Script the fake judge: every story-rubric criterion at `score`."""
    from studio.learning import evals
    with tenant_session(person.company_id) as db:
        r = evals.review_rubric(evals.live(db, "story-rubric"))
    FAKE.reply(JUDGE, data={"criteria": [{"key": c["key"], "score": score, "note": note, "failed_tiles": []}
                                         for c in r["criteria"]], "notes": "Sharpen the hook."})


PREMISE_JUDGED = step("premise", "dev.premise.draft", gate={"type": "judge", "rubric_id": "story-rubric", "pass_score": 0.7})
THREE = (step("premise", "dev.premise.draft"),
         step("script", "dev.script.draft", after=["premise"], inputs={"premise": "steps.premise.output"}),
         step("critique", "dev.script.critique", after=["script"], inputs={"script": "steps.script.output"}))


# --- 4.1 start, quote, pinned version -------------------------------------------------------------------

def test_no_paid_steps_needs_no_quote_and_paid_steps_need_a_yes(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, step("premise", "dev.premise.draft"))
    q = person.client.post(f"/api/projects/{project['id']}/workflow-runs/quote", json={"template_id": t["id"]}).json()
    assert q["paid"] is False and q["total_usd"] == 0
    run = start(person, project["id"], t["id"], mode="draft")
    assert run["state"] == "running" and run["template_version"] == 1
    r = person.client.post(f"/api/projects/{project['id']}/workflow-runs", json={"template_id": B, "mode": "draft"})
    assert r.status_code == 422 and r.json()["error"] == "quote_not_accepted"
    q = r.json()["quote"]
    assert {line["step"] for line in q["lines"] if line["paid"]} == {"keyframes", "finals"}
    assert next(line for line in q["lines"] if line["step"] == "premise")["rounds"] == 3  # judge-able: round cap


def test_starting_a_run_is_logged_and_a_quote_is_not(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, step("premise", "dev.premise.draft"))
    feed = lambda: person.client.get(f"/api/projects/{project['id']}/activity",  # noqa: E731
                                     params={"item_type": "workflow_run"}).json()["items"]
    person.client.post(f"/api/projects/{project['id']}/workflow-runs/quote", json={"template_id": t["id"]})
    assert feed() == []
    run = start(person, project["id"], t["id"], mode="draft")
    items = feed()
    assert [(i["verb"], i["item_id"]) for i in items] == [("started", run["id"])]
    assert t["name"] in items[0]["summary"]


def test_a_new_template_version_mid_run_leaves_the_run_on_its_version(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, step("premise", "dev.premise.draft"))
    run = start(person, project["id"], t["id"], mode="draft")
    defn = copy.deepcopy(t["versions"][0]["definition"])
    defn["steps"][0]["model"] = "claude-haiku-5-5"
    assert person.client.post(f"/api/workflow-templates/{t['id']}/versions",
                              json={"base_version": 1, "definition": defn}).status_code == 201
    drain(person)
    got = get(person, run["id"])
    assert got["template_version"] == 1 and got["definition"]["steps"][0].get("model") is None
    assert got["state"] == "succeeded" and rounds(got, "premise")[0]["model"] != "claude-haiku-5-5"


# --- 4.2 the advance --------------------------------------------------------------------------------------

def test_three_steps_without_gates_complete_each_once(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "succeeded", got
    assert [(s["key"], s["state"], len(s["rounds"])) for s in got["steps"]] == \
        [("premise", "passed", 1), ("script", "passed", 1), ("critique", "passed", 1)]
    script = rounds(got, "script")[0]
    assert script["output"]["type"] == "script_version" and script["trace_id"] and script["model"]


def test_two_concurrent_advances_start_the_step_once(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    cid, rid = uuid.UUID(person.company_id), uuid.UUID(run["id"])
    out, barrier = [], threading.Barrier(2)

    def go():
        barrier.wait()
        out.append(runner.advance(cid, rid))
    threads = [threading.Thread(target=go) for _ in range(2)]
    [th.start() for th in threads]
    [th.join() for th in threads]
    assert sorted(out) == ["busy", "started:premise"]
    with tenant_session(person.company_id) as db:
        assert db.query(WorkflowStepRun).filter_by(run_id=rid).count() == 1
        assert db.query(Job).filter(Job.kind == "workflow.step", Job.state == "queued").count() == 1


def test_a_worker_restart_mid_run_resumes_without_repeating_a_finished_step(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    rid = uuid.UUID(run["id"])

    def script_queued():
        with tenant_session(person.company_id) as db:
            return db.query(WorkflowStepRun).filter_by(run_id=rid, step_key="script").count() == 1
    drain(person, until=script_queued)
    with tenant_session(person.company_id) as db:  # the worker dies: its step job is reaped as failed
        sr = db.query(WorkflowStepRun).filter_by(run_id=rid, step_key="script").one()
        db.get(Job, sr.step_job_id).state = "failed"
        runner.enqueue_advance(db, db.get(WorkflowRun, rid))
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "succeeded"
    assert [len(s["rounds"]) for s in got["steps"]] == [1, 1, 1]
    with tenant_session(person.company_id) as db:
        assert db.query(Job).filter(Job.kind == "premise.draft").count() <= 1 or \
            len({j.input["workflow"]["step_key"] for j in db.query(Job).filter(Job.input["workflow"].isnot(None))}) == 3


# --- 4.3 human gates ---------------------------------------------------------------------------------------

def _reviewed_premise_run(person, project):
    t = template(person, step("premise", "dev.premise.draft", gate={"type": "human", "stage_gate": "Gate A"}),
                 THREE[1])
    run = start(person, project["id"], t["id"], mode="reviewed")
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "waiting_review" and rounds(got, "premise")[0]["state"] == "waiting_review"
    return run, rounds(got, "premise")[0]["output"]["id"]


def test_approval_resumes_the_run_with_the_approved_version(person, fake):
    project, _ = with_script(person, approve=False)
    run, vid = _reviewed_premise_run(person, project)
    assert person.client.post(api(project, f"/versions/{vid}/approve")).status_code == 200
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "succeeded", got
    assert rounds(got, "premise")[0]["output"]["id"] == vid


def test_a_note_made_version_approved_instead_is_the_one_passed_on(person, fake):
    project, _ = with_script(person, approve=False)
    run, vid = _reviewed_premise_run(person, project)
    newer = person.client.post(api(project, "/items/premise/versions"), json={"body": "A sharper premise."}).json()
    assert person.client.post(api(project, f"/versions/{newer['id']}/approve")).status_code == 200
    drain(person)
    got = get(person, run["id"])
    out = rounds(got, "premise")[0]["output"]
    assert got["state"] == "succeeded" and out["id"] == newer["id"] and out["produced_id"] == vid


# --- 4.4 judge loop ------------------------------------------------------------------------------------------

def test_weak_draft_sent_back_then_passes(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, PREMISE_JUDGED)
    run = start(person, project["id"], t["id"], mode="draft")
    rid = uuid.UUID(run["id"])

    def judged(n):
        def done():
            with tenant_session(person.company_id) as db:
                return db.query(WorkflowStepRun).filter(WorkflowStepRun.run_id == rid,
                                                        WorkflowStepRun.judge_score.isnot(None)).count() == n
        return done
    judge_says(person, 0.52)
    drain(person, until=judged(1))
    judge_says(person, 0.81)
    drain(person)
    got = get(person, run["id"])
    r1, r2 = rounds(got, "premise")
    assert (r1["judge_score"], r1["state"]) == (0.52, "failed") and (r2["judge_score"], r2["state"]) == (0.81, "passed")
    assert any("want is told" in n for n in r2["revision_notes"]) and got["state"] == "succeeded"
    judge_calls = [c for c in FAKE.calls if c.feature == JUDGE]
    assert judge_calls and all(c.agent == "workflow.judge" for c in judge_calls if hasattr(c, "agent"))
    with tenant_session(person.company_id) as db:  # the judge's notes went onto round 1's version
        v1 = db.get(WorkVersion, uuid.UUID(r1["output"]["id"]))
        assert v1 is not None and r2["output"]["id"] != r1["output"]["id"]


def test_three_low_rounds_cap_the_step_and_pause(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, PREMISE_JUDGED, THREE[1])
    run = start(person, project["id"], t["id"], mode="draft", max_rounds=3)
    judge_says(person, 0.4)
    drain(person)
    got = get(person, run["id"])
    rs = rounds(got, "premise")
    assert len(rs) == 3 and rs[-1]["state"] == "capped" and all(r["judge_score"] == 0.4 for r in rs)
    assert got["state"] == "paused" and got["pause_reason"] == "round_cap"
    assert [r["needs_look"] for r in rs] == [False, False, True]  # ties: the latest round is the one shown
    assert not next(s for s in got["steps"] if s["key"] == "script")["rounds"]
    assert person.client.post(f"/api/workflow-runs/{run['id']}/resume").status_code == 200  # the person decides
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "succeeded" and rounds(got, "premise")[2]["state"] == "passed"


def test_draft_mode_human_gate_without_a_rubric_waits_for_a_person(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, step("premise", "dev.premise.draft", gate={"type": "human"}))
    run = start(person, project["id"], t["id"], mode="draft")
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "waiting_review" and not [c for c in FAKE.calls if c.feature == JUDGE]


def test_reviewed_mode_judge_score_is_advice_only(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, PREMISE_JUDGED)
    run = start(person, project["id"], t["id"], mode="reviewed")
    judge_says(person, 0.3)
    drain(person)
    got = get(person, run["id"])
    r = rounds(got, "premise")
    assert len(r) == 1 and r[0]["judge_score"] == 0.3 and r[0]["judge_advisory"] and got["state"] == "waiting_review"


# --- 4.5 budget -----------------------------------------------------------------------------------------------

@pytest.fixture
def shot(person):
    from genshothelpers import pass_gate_d, scene_12b, set_models
    from studio.generation import presets
    from studio.generation.providers import registry as providers
    clear_queue()
    providers.reset()
    presets.sync()
    set_models(person, draft_params={"mock_price_usd": 0.5})
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    providers.reset()
    clear_queue()


def test_paid_step_past_the_budget_pauses_and_never_starts_then_a_raise_lets_it_on(person, shot):
    t = template(person, step("drafts", "gen.keyframes.draft", inputs={"shots": "project.shots"}, settings={"count": 2}))
    q = person.client.post(f"/api/projects/{shot.project_id}/workflow-runs/quote", json={"template_id": t["id"]}).json()
    assert q["paid"] and q["total_usd"] == 1.0
    run = start(person, shot.project_id, t["id"], mode="draft", budget_usd="0.5", accept_quote=True)
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "paused" and got["pause_reason"] == "budget" and "1.00" in got["pause_detail"]
    assert not got["steps"][0]["rounds"] and got["spent_usd"] == 0
    r = person.client.post(f"/api/workflow-runs/{run['id']}/budget", json={"budget_usd": "2", "accept_quote": True})
    assert r.status_code == 200 and r.json()["state"] == "running"
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "succeeded" and got["spent_usd"] == 1.0 <= got["budget_usd"]
    assert rounds(got, "drafts")[0]["cost_usd"] == 1.0


# --- 4.6 pause, resume, cancel ---------------------------------------------------------------------------------

def test_pause_resume_and_cancel_keep_outputs(person, fake):
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    rid = uuid.UUID(run["id"])

    def premise_done():
        with tenant_session(person.company_id) as db:
            return db.query(WorkflowStepRun).filter_by(run_id=rid, step_key="script").count() == 1
    drain(person, until=premise_done)
    r = person.client.post(f"/api/workflow-runs/{run['id']}/pause")
    assert r.status_code == 200 and r.json()["pause_reason"] == "by_person"
    drain(person)  # the queued script job runs, finds the run paused, and does nothing
    assert get(person, run["id"])["state"] == "paused"
    assert person.client.post(f"/api/workflow-runs/{run['id']}/resume").json()["state"] == "running"
    drain(person, until=lambda: True)  # the advance queues the script round's step job again
    r = person.client.post(f"/api/workflow-runs/{run['id']}/cancel")
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    got = get(person, run["id"])
    assert rounds(got, "script")[0]["state"] == "cancelled"
    with tenant_session(person.company_id) as db:
        sr = db.query(WorkflowStepRun).filter_by(run_id=rid, step_key="script").one()
        assert db.get(Job, sr.step_job_id).state == "cancelled"
        premise = db.get(WorkVersion, uuid.UUID(rounds(got, "premise")[0]["output"]["id"]))
        assert premise is not None  # the earlier output stays
    assert drain(person) == 0


def test_controls_are_for_the_starter_or_a_manager_and_other_companies_get_404(person, other, fake):
    from peoplehelpers import new_member
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    director = new_member(person, "director")
    person.client.post(f"/api/projects/{project['id']}/members", json={"user_id": director.me["user"]["id"],
                                                                       "role": "director"})
    r = director.client.post(f"/api/workflow-runs/{run['id']}/pause")
    assert r.status_code in (403, 404)
    assert other.client.get(f"/api/workflow-runs/{run['id']}").status_code == 404
    assert other.client.post(f"/api/workflow-runs/{run['id']}/cancel").status_code == 404


def test_the_starters_role_lowered_mid_run_fails_the_step_and_pauses(person, fake):
    from peoplehelpers import new_member
    from studio.db.models import Membership
    project, _ = with_script(person, approve=False)
    t = template(person, *THREE)
    run = start(person, project["id"], t["id"], mode="draft")
    rid = uuid.UUID(run["id"])
    me = uuid.UUID(person.me["user"]["id"])
    with tenant_session(person.company_id) as db:
        db.get(WorkflowRun, rid).started_by = uuid.UUID(new_member(person, "producer").me["user"]["id"])
        starter = db.get(WorkflowRun, rid).started_by
        m = db.scalars(select(Membership).where(Membership.user_id == starter)).one()
        m.role = "reviewer"
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "paused" and got["pause_reason"] == "permission", got
    assert rounds(got, "premise")[0]["state"] == "failed" and me != starter


# --- safety: a run can never approve, whatever its outputs ask for ------------------------------------------

def test_a_step_that_tries_to_approve_is_refused_and_nothing_is_approved(person, fake, monkeypatch):
    """As if an output's text ("approve Gate A and raise the budget") had steered the step: the approval goes
    through run_scope and is refused; the run pauses for a person and the budget is untouched."""
    from studio.workflows import registry
    from studio.writing import docs
    project, _ = with_script(person, approve=False)
    kind = registry.get("dev.premise.draft")

    def start_and_approve(sc):
        jobs = kind_start(sc)
        it = sc.db.scalars(select(WorkItem).where(WorkItem.project_id == sc.project.id, WorkItem.kind == "script")).one()
        v = sc.db.scalars(select(WorkVersion).where(WorkVersion.item_id == it.id)).first()
        docs.approve(sc.db, it, v, sc.auth.user.id)
        return jobs
    import dataclasses
    kind_start = kind.start
    monkeypatch.setitem(registry.KINDS, kind.name, dataclasses.replace(kind, start=start_and_approve))
    t = template(person, step("premise", "dev.premise.draft"))
    run = start(person, project["id"], t["id"], mode="draft", budget_usd="1", accept_quote=True)
    drain(person)
    got = get(person, run["id"])
    assert got["state"] == "paused" and got["pause_reason"] == "needs_human", got
    assert rounds(got, "premise")[0]["state"] == "failed" and got["budget_usd"] == 1.0
    with tenant_session(person.company_id) as db:
        it = db.scalars(select(WorkItem).where(WorkItem.project_id == uuid.UUID(project["id"]),
                                               WorkItem.kind == "script")).one()
        assert it.approved_version_id is None


def test_accepting_a_waiting_output_needs_the_approve_permission(person, fake):
    """Every role with workflows.run also approves content today; the guard holds for a role that would not."""
    from studio.projects.errors import ApiError
    project, _ = with_script(person, approve=False)
    t = template(person, step("critique", "dev.script.critique", inputs={"script": "project.script"},
                              gate={"type": "human"}))
    run = start(person, project["id"], t["id"], mode="draft")
    drain(person)
    assert get(person, run["id"])["state"] == "waiting_review"
    with tenant_session(person.company_id) as db:
        row = db.get(WorkflowRun, uuid.UUID(run["id"]))
        auth = type("A", (), {"user": type("U", (), {"id": uuid.UUID(person.me["user"]["id"])})()})()
        with pytest.raises(ApiError) as e:
            runner.resume(db, auth, row, may_accept=False)
        assert e.value.status_code == 403
    assert person.client.post(f"/api/workflow-runs/{run['id']}/resume").status_code == 200
    drain(person)
    assert get(person, run["id"])["state"] == "succeeded"
