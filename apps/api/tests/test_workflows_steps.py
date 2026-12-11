# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 2.1-2.2: the step kind catalogue, and every development-stages kind run through its adapter (the
button's route, as the run's starter, inside run_scope) with the fake model: a new output whose lineage leads
to the run, step, round, prompt version and model."""
import uuid

import pytest

from jobhelpers import clear_queue
from prepro import with_breakdown
from studio.db import tenant_session
from studio.db.models import Job
from studio.llm.fake import FAKE
from studio.workflows import steps
from studio.writing.models import WorkVersion
from test_breakdown import with_script
from workflowhelpers import definition, make_run, queue_round, step, step_run


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()
    clear_queue()


def test_catalogue_lists_inputs_output_and_paid(person):
    r = person.client.get("/api/workflow-step-kinds")
    assert r.status_code == 200, r.text
    kinds = {k["name"]: k for k in r.json()}
    assert set(kinds) >= {"dev.premise.draft", "dev.script.draft", "dev.script.critique", "dev.breakdown.draft",
                          "pre.cards.draft", "pre.references.research", "gen.keyframes.draft", "gen.keyframes.final"}
    script = kinds["dev.script.draft"]
    assert script["output_type"] == "script_version" and script["paid"] is False
    assert script["inputs"][0]["name"] == "premise" and script["inputs"][0]["accepts"] == ["premise_version"]
    assert kinds["gen.keyframes.draft"]["paid"] is True and kinds["gen.keyframes.draft"]["model_kind"] == "image"
    from studio.llm.estimate import PRICES
    assert script["models"] == list(PRICES) and "claude-sonnet-5-5" in script["models"]
    assert "mock:image" in kinds["gen.keyframes.draft"]["models"]


def test_catalogue_needs_the_run_permission(person, other):
    from peoplehelpers import new_member
    artist = new_member(person, "artist")
    assert artist.client.get("/api/workflow-step-kinds").status_code == 403


def _started_project(person):
    project = person.project("Workflow steps")
    assert person.client.post(f"/api/projects/{project['id']}/writing/start",
                              json={"entry": "idea", "text": "A lighthouse keeper's last night", "brief": ""}).status_code == 201
    return project


def _run_one(person, project_id, kind, inputs=None, model="claude-sonnet-5-5"):
    defn = definition(step("s", kind, inputs=inputs or {}, model=model))
    run_id = make_run(person, project_id, defn)
    sr_id = queue_round(person, run_id, "s")
    sr = steps.execute(uuid.UUID(person.company_id), sr_id)
    sr = step_run(person, sr_id)
    assert sr.state == "judging", sr.error
    return run_id, sr


def _lineage_check(person, run_id, sr, model="claude-sonnet-5-5"):
    with tenant_session(person.company_id) as db:
        v = db.get(WorkVersion, uuid.UUID(sr.output_ref["id"]))
        prov = steps.provenance(db, v.lineage)
        job = db.get(Job, sr.job_id)
        assert job.state == "succeeded" and job.input["model"] == model
    assert prov["run_id"] == str(run_id) and prov["step_key"] == "s" and prov["round"] == 1
    assert prov["model"] == model and "prompt_version_id" in prov
    assert sr.model == model and sr.trace_id == sr.job_id


@pytest.mark.parametrize("kind", ["dev.premise.draft", "dev.script.draft", "dev.script.critique",
                                  "dev.breakdown.draft"])
def test_each_development_kind_makes_a_traced_output(person, fake, kind):
    if kind == "dev.premise.draft":
        project = _started_project(person)
    elif kind == "dev.breakdown.draft":
        from prepro import DATA, BREAKDOWN_JOB
        import copy
        FAKE.reply(BREAKDOWN_JOB, data=copy.deepcopy(DATA))
        project, _ = with_script(person)
    else:
        project, _ = with_script(person, approve=False)
    run_id, sr = _run_one(person, project["id"], kind)
    if kind == "dev.script.critique":
        assert sr.output_ref["type"] == "critique"
        with tenant_session(person.company_id) as db:
            job = db.get(Job, sr.job_id)
            assert job.input["workflow"]["run_id"] == str(run_id) and job.input["model"] == "claude-sonnet-5-5"
        return
    assert sr.output_ref["type"] == {"dev.premise.draft": "premise_version", "dev.script.draft": "script_version",
                                     "dev.breakdown.draft": "breakdown_version"}[kind]
    _lineage_check(person, run_id, sr)


def test_step_runs_as_the_starter_and_fails_without_the_right(person, fake):
    from peoplehelpers import new_member
    project = _started_project(person)
    reviewer = new_member(person, "reviewer")
    defn = definition(step("s", "dev.premise.draft"))
    run_id = make_run(person, project["id"], defn, user_id=uuid.UUID(reviewer.me["user"]["id"]))
    sr_id = queue_round(person, run_id, "s")
    steps.execute(uuid.UUID(person.company_id), sr_id)
    sr = step_run(person, sr_id)
    assert sr.state == "failed" and sr.inputs["refusal"] == "permission" and "content.edit" in sr.error


def test_gate_refusal_of_the_button_is_the_steps_refusal(person, fake):
    project = _started_project(person)  # no approved premise: the script route refuses (Gate A)
    run_id = make_run(person, project["id"], definition(step("s", "dev.script.draft")))
    sr_id = queue_round(person, run_id, "s")
    steps.execute(uuid.UUID(person.company_id), sr_id)
    sr = step_run(person, sr_id)
    assert sr.state == "failed" and sr.inputs["refusal"] == "needs_human"


def test_cards_and_breakdown_chain(person, fake):
    project = with_breakdown(person)
    run_id, sr = _run_one(person, project["id"], "pre.cards.draft")
    assert sr.output_ref["type"] == "card_versions" and sr.output_ref["ids"]


# --- 2.3 generation kinds (mock provider) ---------------------------------------------------------------------

@pytest.fixture
def shot(person):
    from genshothelpers import pass_gate_d, scene_12b, set_models
    from studio.generation import presets
    from studio.generation.providers import registry as providers
    clear_queue()
    providers.reset()
    presets.sync()
    set_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    providers.reset()


def _estimate(person, run_id, key):
    from studio.db.models import Project
    from studio.workflows import definition as d, registry
    from studio.workflows.models import WorkflowRun
    with tenant_session(person.company_id) as db:
        run = db.get(WorkflowRun, run_id)
        project = db.get(Project, run.project_id)
        st = d.parse(run.definition).step(key)
        auth = steps.starter_auth(db, run, project)
        sc = steps.StepContext(db=db, auth=auth, project=project, run=run, step=st, kind=registry.get(st.kind),
                               round=1, inputs={}, previous=None, notes=[])
        return sc.kind.estimate(sc)


def test_keyframe_drafts_then_finals_with_quotes(person, shot):
    from decimal import Decimal
    from studio.generation.models import Keyframe, Quote
    defn = definition(step("drafts", "gen.keyframes.draft", inputs={"shots": "project.shots"}, model="mock:image",
                           settings={"count": 2}),
                      step("finals", "gen.keyframes.final", after=["drafts"],
                           inputs={"keyframes": "steps.drafts.output"}, model="mock:image"))
    run_id = make_run(person, shot.project_id, defn, budget="5")
    assert _estimate(person, run_id, "drafts") == Decimal(0)  # the mock provider is free: a quote, priced 0
    with tenant_session(person.company_id) as db:
        assert db.query(Quote).count() == 0  # estimating writes no quote
    sr_id = queue_round(person, run_id, "drafts")
    steps.execute(uuid.UUID(person.company_id), sr_id)
    sr = step_run(person, sr_id)
    assert sr.state == "judging", sr.error
    assert sr.output_ref["type"] == "keyframes" and len(sr.output_ref["ids"]) == 2
    with tenant_session(person.company_id) as db:
        q = db.get(Quote, uuid.UUID(sr.output_ref["quote_ids"][0]))
        assert q.accepted_via == "workflow_run" and q.accepted_run_id == run_id
        ks = db.query(Keyframe).filter(Keyframe.id.in_([uuid.UUID(i) for i in sr.output_ref["ids"]])).all()
        assert all(k.state == "ready" for k in ks)
        job = db.get(Job, sr.job_id)
        assert job.input["workflow"]["step_key"] == "drafts" and job.state == "succeeded"
    # choose a draft as a person would; the final step quotes and renders its final
    assert person.client.post(f"/api/shots/{shot.shot_id}/keyframes/{sr.output_ref['ids'][0]}/choose").status_code == 200
    with tenant_session(person.company_id) as db:
        from studio.workflows.models import WorkflowStepRun
        db.get(WorkflowStepRun, sr_id).state = "passed"
    assert _estimate(person, run_id, "finals") == Decimal(0)
    sr2_id = queue_round(person, run_id, "finals")
    steps.execute(uuid.UUID(person.company_id), sr2_id)
    sr2 = step_run(person, sr2_id)
    assert sr2.state == "judging", sr2.error and sr2.output_ref["type"] == "final_keyframes"
    assert len(sr2.output_ref["ids"]) == 1


def test_paid_keyframes_are_quoted_and_refused_past_the_budget(person, shot):
    from decimal import Decimal
    from genshothelpers import set_models
    set_models(person, draft_params={"mock_price_usd": 0.5})
    defn = definition(step("drafts", "gen.keyframes.draft", inputs={"shots": "project.shots"}, settings={"count": 2}))
    run_id = make_run(person, shot.project_id, defn, budget="0.5")
    assert _estimate(person, run_id, "drafts") == Decimal("1.0")
    sr_id = queue_round(person, run_id, "drafts")
    steps.execute(uuid.UUID(person.company_id), sr_id)
    sr = step_run(person, sr_id)
    assert sr.state == "failed" and sr.inputs["refusal"] == "budget" and sr.cost_usd == 0
    from studio.generation.models import Keyframe
    with tenant_session(person.company_id) as db:
        assert db.query(Keyframe).count() == 0
