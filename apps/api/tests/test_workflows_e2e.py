# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 5.1: end to end with fake adapters. A template drafted by the copilot is saved, run in draft mode
on a seeded project, judged (sent back once, then passed), and every output version leads to its run, step,
round and trace."""
import uuid

from sqlalchemy import text

from studio.db import tenant_session
from studio.llm.fake import FAKE
from studio.workflows import steps
from studio.writing.models import WorkVersion
from test_breakdown import with_script
from test_workflows_draft import run_draft, scripted  # noqa: F401 - fixture
from test_workflows_runs import JUDGE, judge_says, rounds
from workflowhelpers import drain


def test_copilot_drafted_template_runs_in_draft_mode_with_traced_outputs(person, scripted):  # noqa: F811
    project, _ = with_script(person, approve=False)
    proposal = {"schema": "studio.workflow/1", "defaults": {"max_rounds": 3}, "steps": [
        {"key": "premise", "kind": "dev.premise.draft", "inputs": {"idea": "project.idea"},
         "gate": {"type": "judge", "rubric_id": "story-rubric", "pass_score": 0.7}},
        {"key": "script", "kind": "dev.script.draft", "after": ["premise"], "inputs": {"premise": "steps.premise.output"}},
        {"key": "critique", "kind": "dev.script.critique", "after": ["script"], "inputs": {"script": "steps.script.output"}}]}
    scripted.append(proposal)
    res = run_draft(person, {"description": "premise judged against the story rubric, then script and critique"})
    assert res["valid"], res["problems"]
    r = person.client.post("/api/workflow-templates", json={"name": "Judged premise", "definition": res["definition"],
                                                            "note": "Drafted with the copilot"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = person.client.post(f"/api/projects/{project['id']}/workflow-runs", json={"template_id": tid, "mode": "draft"})
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    rid = uuid.UUID(run_id)

    def judged():
        from studio.workflows.models import WorkflowStepRun
        with tenant_session(person.company_id) as db:
            return db.query(WorkflowStepRun).filter(WorkflowStepRun.run_id == rid,
                                                    WorkflowStepRun.judge_score.isnot(None)).count() == 1
    judge_says(person, 0.52)
    drain(person, until=judged)
    judge_says(person, 0.81)
    drain(person)
    got = person.client.get(f"/api/workflow-runs/{run_id}").json()
    assert got["state"] == "succeeded", got
    assert [len(s["rounds"]) for s in got["steps"]] == [2, 1, 1]
    assert [c for c in FAKE.calls if c.feature == JUDGE]
    with tenant_session(person.company_id) as db:
        for key in ("premise", "script"):
            for rd in rounds(got, key):
                v = db.get(WorkVersion, uuid.UUID(rd["output"]["id"]))
                prov = steps.provenance(db, v.lineage)
                assert prov["run_id"] == run_id and prov["step_key"] == key and prov["round"] == rd["round"]
                assert rd["trace_id"] == prov["job_id"]
                traced = db.execute(text("select workflow from traces where job_id = :j"),
                                    {"j": prov["job_id"]}).scalar()
                assert traced == run_id, f"no trace grouped under the run for {key} round {rd['round']}"
