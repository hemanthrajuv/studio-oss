# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 3.2: drafting a template with the copilot (the workflow.draft_template job): a valid draft with its
diff, a draft fixed on the one retry, and one still invalid; no template rows are written."""
import copy
import uuid

import pytest

from jobhelpers import claim_until, clear_queue, job_row
from studio.db import tenant_session
from studio.jobs.worker import Worker
from studio.llm import fake as fake_mod
from studio.llm.fake import FAKE
from studio.workflows.draft import JOB
from studio.workflows.models import WorkflowTemplate, WorkflowTemplateVersion

B = "builtin:film-pipeline"


@pytest.fixture
def scripted(monkeypatch):
    """FAKE answers the draft feature from a list, one answer per call."""
    clear_queue()
    FAKE.reset()
    answers: list = []
    real = fake_mod.FakeAdapter.complete

    def complete(self, req, stream):
        if req.feature == JOB and answers:
            self.reply(JOB, data=answers.pop(0))
        return real(self, req, stream)
    monkeypatch.setattr(fake_mod.FakeAdapter, "complete", complete)
    yield answers
    FAKE.reset()
    clear_queue()


def builtin(person):
    return person.client.get(f"/api/workflow-templates/{B}/versions/1").json()["definition"]


def music_video(person):
    """No critique, judge gates on keyframes... the steps a model might propose from the builtin."""
    d = copy.deepcopy(builtin(person))
    d["steps"] = [s for s in d["steps"] if s["key"] != "critique"]
    for s in d["steps"]:
        if s["key"] == "keyframes":
            s["gate"] = {"type": "judge", "rubric_id": "keyframe-basics", "pass_score": 0.75}
    return d


def run_draft(person, body):
    r = person.client.post("/api/workflow-templates/draft", json=body)
    assert r.status_code == 202, r.text
    job_id = uuid.UUID(r.json()["id"])
    Worker(["llm"]).run(claim_until("llm", job_id))
    job = job_row(person, job_id)
    assert job.state == "succeeded", job.error
    return job.result


def no_rows(person):
    with tenant_session(person.company_id) as db:
        return db.query(WorkflowTemplate).count() == 0 and db.query(WorkflowTemplateVersion).count() == 0


def test_valid_draft_with_its_diff_and_no_rows(person, scripted):
    scripted.append(music_video(person))
    res = run_draft(person, {"description": "a music video workflow with no critique and judge gates on keyframes",
                             "start_from": {"template_id": B}})
    assert res["valid"] and res["attempts"] == 1 and res["problems"] == []
    assert res["diff"]["removed"] == ["critique"] and res["diff"]["added"] == []
    assert [c["key"] for c in res["diff"]["changed"]] == ["keyframes"]
    assert res["start"] == {"template_id": B, "version": 1}
    assert no_rows(person)
    sent = [c for c in FAKE.calls if c.feature == JOB]
    assert len(sent) == 1 and "music video" in sent[0].prompt and "dev.script.critique" in sent[0].prompt


def test_draft_fixed_on_the_retry(person, scripted):
    bad = music_video(person)
    bad["steps"][0]["kind"] = "dev.premise.dream"
    scripted.extend([bad, music_video(person)])
    res = run_draft(person, {"description": "music video", "start_from": {"template_id": B}})
    assert res["valid"] and res["attempts"] == 2
    retry = [c for c in FAKE.calls if c.feature == JOB][1]
    assert "unknown step kind 'dev.premise.dream'" in retry.prompt
    assert no_rows(person)


def test_still_invalid_is_shown_with_its_problems(person, scripted):
    bad = music_video(person)
    bad["steps"][0]["kind"] = "dev.premise.dream"
    scripted.extend([bad, copy.deepcopy(bad)])
    res = run_draft(person, {"description": "music video"})
    assert res["valid"] is False and res["attempts"] == 2
    assert res["problems"][0]["step"] == "premise" and "unknown step kind" in res["problems"][0]["problem"]
    assert no_rows(person)


def test_drafting_needs_the_manage_permission(person):
    from peoplehelpers import new_member
    director = new_member(person, "director")
    r = director.client.post("/api/workflow-templates/draft", json={"description": "x"})
    assert r.status_code == 403
