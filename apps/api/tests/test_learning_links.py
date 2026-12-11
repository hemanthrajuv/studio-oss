# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 3.2: a mock-provider take's trace gains judge and human spans, and a rejection flags the
generation span that made it."""
import uuid

import pytest
from sqlalchemy import select, text

from genshothelpers import pass_gate_d, scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.generation import presets
from studio.generation.providers import registry
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from studio.review.models import AutoCheck
from videotakehelpers import keyframe, run_quote_jobs, set_shot, set_video_models


@pytest.fixture
def film(person, monkeypatch):
    """Shot 12B with a ready keyframe, mock video models and automatic checks on (as review's e2e test)."""
    monkeypatch.setenv("STUDIO_AUTOCHECK_DEFAULT", "on")
    clear_queue()
    FAKE.reset()
    registry.reset()
    presets.sync()
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    set_shot(person, sc.shot_id, motion_prompt="Nell raises the lamp slowly; rain runs down the glass",
             pair_type="cut_inside", seconds=4)
    kid = keyframe(person, sc.project_id, sc.shot_id)
    yield {"owner": person, "project": sc.project_id, "shot": sc.shot_id, "keyframe": kid,
           "reviewer": new_member(person, "reviewer", "Rae Reviewer")}
    registry.reset()
    FAKE.reset()


def lineage_trace(person, kind, sid):
    from studio.review import subjects
    with tenant_session(person.company_id) as db:
        return subjects.load(db, kind, uuid.UUID(sid)).lineage["trace_id"]


def spans(trace_id):
    with owner_engine().connect() as c:
        return c.execute(text("select kind, name, flag, refs, model from trace_spans where trace_id = :t "
                              "order by started_at"), {"t": trace_id}).mappings().all()


def test_reject_a_take_links_generation_judge_and_human_spans(film):
    kid, producer, reviewer = film["keyframe"], film["owner"], film["reviewer"]
    r = producer.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201, r.text  # the keyframe gate's sign-off
    r = producer.client.post(f"/api/keyframes/{kid}/pairs/quote", json={})
    assert r.status_code == 201, r.text
    run_quote_jobs(film["owner"], r.json()["quote"]["id"])
    takes = [t for t in producer.client.get(f"/api/shots/{film['shot']}/takes").json()["takes"] if t["slot"]]
    a = next(t for t in takes if t["slot"] == "A")
    b = next(t for t in takes if t["slot"] == "B")

    # the take's lineage names the trace of the run that made it
    trace_id = lineage_trace(producer, "take", a["id"])
    assert trace_id and [s["kind"] for s in spans(trace_id)].count("generation") == 1
    # and the take and keyframe pages get it too ("Open the full trace")
    assert producer.client.get(f"/api/takes/{a['id']}").json()["trace_id"] == str(trace_id)
    k = producer.client.get(f"/api/keyframes/{kid}").json()
    k_lin = lineage_trace(producer, "keyframe", kid)  # this fixture's keyframe was made without a traced run
    assert "trace_id" in k and k["trace_id"] == (str(k_lin) if k_lin else None)
    # the lineage names the library prompt and version that made an output (none when there is none)
    from studio.prompts.resolve import resolve, stamp
    with tenant_session(film["owner"].company_id) as db:
        stamp(db, "take", a["id"], resolve(db, film["owner"].company_id, "take.image-to-video"))
    a_lin = producer.client.get(f"/api/takes/{a['id']}").json()
    assert (a_lin["prompt_key"], a_lin["prompt_version_label"]) == ("take.image-to-video", "1")
    b_lin = producer.client.get(f"/api/takes/{b['id']}").json()
    assert b_lin["prompt_key"] is None and b_lin["prompt_version_label"] is None
    assert k["prompt_key"] is None

    FAKE.reply("review.judge", data={
        "criteria": [{"key": "gaze", "score": 0.1, "note": "Nell looks into the lens", "failed_tiles": [1, 2]}]
        + [{"key": k, "score": 0.9, "note": "holds", "failed_tiles": []}
           for k in ("identity", "outfit", "props", "scale", "morph")],
        "notes": "Gaze to lens."})
    with tenant_session(film["owner"].company_id) as db:
        c = db.scalars(select(AutoCheck).where(AutoCheck.subject_id == a["id"])).one()
    Worker(["render"]).run(claim_until("render", c.job_id))
    with tenant_session(film["owner"].company_id) as db:
        judge_job = db.get(AutoCheck, c.id).job_id
    Worker(["llm"]).run(claim_until("llm", judge_job))

    r = reviewer.client.post(f"/api/review/take/{a['id']}/verdict",
                             json={"verdict": "rejected", "reason": "looks_at_lens"})
    assert r.status_code == 201, r.text
    got = spans(trace_id)
    kinds = [s["kind"] for s in got]
    assert {"generation", "judge", "human"} <= set(kinds)
    gen = next(s for s in got if s["kind"] == "generation")
    judge = next(s for s in got if s["kind"] == "judge")
    human = next(s for s in got if s["kind"] == "human")
    assert gen["flag"] is True and gen["model"] == "mock:video"
    assert judge["refs"]["passed"] is False and judge["refs"]["judge_trace_id"] == str(judge_job)
    assert human["name"] == "rejected: looks_at_lens" and human["refs"]["verdict"] == "rejected"
    assert not any(s["flag"] for s in got if s["kind"] != "generation")
    flag = next(f for f in producer.client.get(f"/api/projects/{film['project']}/flags").json()
                if f["subject_id"] == a["id"])
    assert flag["trace_id"] == trace_id  # the flag's lineage carries the real trace id

    # an approval adds a human span and flags nothing
    r = reviewer.client.post(f"/api/review/take/{b['id']}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201
    b_trace = lineage_trace(producer, "take", b["id"])
    got_b = spans(b_trace)
    assert any(s["kind"] == "human" and s["name"] == "approved" for s in got_b)
    assert not any(s["flag"] for s in got_b)
