# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 8.1: the whole loop on the mock provider and the fake adapter, through the routes and workers.

generate keyframes → reject three for "looks at the lens" → the cluster appears → suggest → candidate → eval
(the candidate wins) → promote → a new output records the new version → the model pick's team rating moved.

Generation assembles keyframe prompts from parts and does not resolve a library key yet (design.md, "Recording
points (4.1)"), so `_generate` makes the two calls generation will make when it adopts `keyframe.still`:
`prompts.resolve` for the live version and `prompts.stamp` on each output. Everything else is the product path.
"""
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import pass_gate_d, scene_12b, set_models
from jobhelpers import claim_until, clear_queue
from studio.db import owner_engine, tenant_session
from studio.generation import catalog, presets
from studio.generation.catalog import CatalogModel
from studio.generation.providers import registry
from studio.generation.providers.contract import ModelSpec
from studio.jobs.worker import Worker
from studio.learning import model_picks, packs_loader
from studio.llm.fake import FAKE
from studio.preproduction.models import Shot
from studio.prompts.resolve import resolve, stamp

ACK = {"uncalibrated_ack": True}  # evals-and-arena: promoting on an uncalibrated judge needs the acknowledgement

KEY = "keyframe.still"
STILL_V1 = "f1ac7bfd-d44e-4667-b192-e8ffcbc54e7a"  # keyframe.still v1 in library/library.sqlite
MOCK, OTHER = "mock:image", "fal:nano-banana-2.1"
VARS = {"style": "Photoreal film still", "framing": "Close-up", "subject": "Nell", "action": "raises the lamp",
        "gaze": "the window", "setting": "A lighthouse at night", "light": "Lamp light from the left"}
PROPOSED = ("{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}} off to one side of frame, never into "
            "the lens. {{setting}}. {{light}}.")
CRITERIA = ["gaze", "identity", "outfit", "prop_count", "scale"]


@pytest.fixture
def s(person, monkeypatch):
    clear_queue()
    FAKE.reset()
    registry.reset()
    presets.sync()
    packs_loader.load(enqueue_sync=False)  # the craft index the suggestion cites (instance-wide; load it here)
    set_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    models = [CatalogModel(ModelSpec(model_id=m, label=m.split(":")[1], kind="image", operations=["image.generate"]),
                           m.split(":")[0], m.split(":")[0], False, available=True) for m in (MOCK, OTHER)]
    monkeypatch.setattr(catalog, "for_company", lambda db, company_id: models)
    yield sc
    registry.reset()
    FAKE.reset()


def _work(pool, job_id):
    Worker([pool]).run(claim_until(pool, uuid.UUID(str(job_id))))


def _generate(person, s, n) -> list[str]:
    """n keyframes for the shot through the quote route and the gen worker, stamped with the live version."""
    before = {k["id"] for k in person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()}
    r = person.client.post(f"/api/shots/{s.shot_id}/keyframes/quote", json={"count": n})
    assert r.status_code == 201, r.text
    for job_id, _state, _ in jobs_of_quote(person, r.json()["quote"]["id"]):
        _work("gen", job_id)
    made = [k for k in person.client.get(f"/api/shots/{s.shot_id}/keyframes").json() if k["id"] not in before]
    assert len(made) == n and all(k["state"] == "ready" and k["model_id"] == MOCK for k in made)
    with tenant_session(person.company_id) as db:
        p = resolve(db, person.company_id, KEY)  # what generation will call once it adopts the key
        for k in made:
            stamp(db, "keyframe", k["id"], p)
    return [k["id"] for k in made]


def _verdict(person, kid, verdict, **extra):
    r = person.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": verdict, **extra})
    assert r.status_code == 201, r.text


def _rating(person, s):
    with tenant_session(person.company_id) as db:
        sc = model_picks.shot_scenario(db, db.get(Shot, uuid.UUID(s.shot_id)))
        assert sc is not None
        out = model_picks.rank(db, person.company_id, sc.key, project_id=uuid.UUID(s.project_id))
    return next(m for m in out["models"] if m["model_id"] == MOCK)


def _judge_candidate_wins(monkeypatch):
    """The fake judge scores the candidate's pictures 0.9 and the live version's 0.6, in (case, variant) order."""
    queue, orig = [0.9, 0.6, 0.9, 0.6], FAKE.complete

    def complete(req, stream):
        if req.feature == "evals.score":
            sc = queue.pop(0)
            FAKE.reply("evals.score", data={"criteria": [{"key": k, "score": sc, "note": "", "failed_tiles": []}
                                                         for k in CRITERIA], "notes": ""})
        return orig(req, stream)
    monkeypatch.setattr(FAKE, "complete", complete)


def test_the_loop_end_to_end_on_mock_and_fake(person, s, monkeypatch):
    start = _rating(person, s)
    assert start["votes"] == 0 and start["team_rating"] is None

    # 1. generate, and reject three for the same cause
    kids = _generate(person, s, 3)
    with owner_engine().connect() as c:
        assert set(map(str, c.execute(text("select prompt_version_id from keyframes where id = any(cast(:k as uuid[]))"),
                                      {"k": kids}).scalars())) == {STILL_V1}
    for i, kid in enumerate(kids):
        _verdict(person, kid, "rejected", reason="looks_at_lens", note=f"stares into the lens ({i + 1})")
    rejected = _rating(person, s)
    assert rejected["votes"] == 3 and rejected["team_rating"] == 0.0

    # 2. the cluster appears
    lens = next(c for c in person.client.get("/api/feedback/clusters").json()
                if c["reason"] == "looks_at_lens" and c["prompt_key"] == KEY)
    assert lens["count"] == 3 and lens["stage"] == "flagged"

    # 3. suggest (fake adapter) → candidate
    clear_queue()
    FAKE.reply("patterns.suggest", data={"explanation": "The prompt never names where she looks.",
                                         "proposed_text": PROPOSED, "entry_ids": ["eyeline-and-the-lens"]})
    r = person.client.post(f"/api/feedback/clusters/{lens['id']}/suggest")
    assert r.status_code == 202, r.text
    _work("llm", r.json()["job_id"])
    sent = str(FAKE.calls[-1].prompt)
    assert "stares into the lens (1)" in sent and "eyeline-and-the-lens" in sent
    assert person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["stage"] == "suggested"
    r = person.client.post(f"/api/feedback/clusters/{lens['id']}/candidate", json={})
    assert r.status_code == 201, r.text
    cand = r.json()["version_id"]

    # 4. eval on the mock provider: the candidate wins
    r = person.client.post("/api/eval-sets", json={"name": "lens", "prompt_key": KEY, "rubric_key": "keyframe-basics"})
    assert r.status_code == 201, r.text
    set_id = r.json()["id"]
    for i in range(2):
        r = person.client.post(f"/api/eval-sets/{set_id}/cases", json={
            "variables": {**VARS, "subject": f"Nell {i}"}, "inputs": {"seed": 10 + i, "width": 64, "height": 64}})
        assert r.status_code == 201, r.text
    r = person.client.post("/api/evals/quote", json={"prompt_key": KEY, "candidate_version_id": cand,
                                                     "eval_set": set_id, "project_id": s.project_id,
                                                     "model_id": MOCK})
    assert r.status_code == 201, r.text
    q = r.json()
    r = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]})
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    _judge_candidate_wins(monkeypatch)
    for job_id, _state, _ in jobs_of_quote(person, q["quote_id"]):
        _work("gen", job_id)
    with owner_engine().connect() as c:
        judge_job = c.execute(text("select job_id from eval_runs where id = :r"), {"r": run_id}).scalar()
    _work("llm", judge_job)
    run = person.client.get(f"/api/evals/runs/{run_id}").json()
    assert run["status"] == "done" and run["won"] is True and run["candidate_mean"] > run["live_mean"]
    assert person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["stage"] == "evaluated"

    # 5. promote
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json=ACK)
    assert r.status_code == 200, r.text
    assert person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["stage"] == "live"
    label = next(v["label"] for v in person.client.get(f"/api/prompts/{KEY}").json()["versions"] if v["id"] == cand)

    # 6. a new output records the new version
    (new,) = _generate(person, s, 1)
    lin = person.client.get(f"/api/keyframes/{new}").json()
    assert lin["prompt_version_id"] == cand
    assert (lin["prompt_key"], lin["prompt_version_label"]) == (KEY, label)
    _verdict(person, new, "approved")

    # 7. the model pick's team rating moved with the verdicts
    after = _rating(person, s)
    assert after["votes"] == 4 and after["team_rating"] == 0.25 and after["team_rating"] > rejected["team_rating"]
    assert after["blended"] != rejected["blended"]

    # no real model anywhere: every LLM call recorded went to the fake adapter, every picture to the mock provider
    with owner_engine().connect() as c:
        recorded = sorted(c.execute(text("select feature from model_calls where company_id = :c"),
                                    {"c": person.company_id}).scalars())
        gen = set(c.execute(text("select distinct provider_id from generation_runs where company_id = :c"),
                            {"c": person.company_id}).scalars())
    assert recorded == sorted(call.feature for call in FAKE.calls) == ["evals.score"] * 4 + ["patterns.suggest"]
    assert gen == {"mock"}


def test_file_replies_can_answer_by_what_the_prompt_says(tmp_path, monkeypatch):
    """The e2e worker reads canned replies from a file: `when` lets one feature answer the candidate and the
    live version differently (the judge prompt names the variant)."""
    import json

    from studio.llm.base import Request
    from studio.llm.untrusted import Untrusted

    def score(v):
        return {"criteria": [{"key": "gaze", "score": v, "note": "", "failed_tiles": []}], "notes": ""}
    path = tmp_path / "replies.json"
    path.write_text(json.dumps({"evals.score": {
        "when": [{"prompt_contains": "(candidate)", "data": score(0.9)}, {"prompt_contains": "(oops)", "error": "x"}],
        "data": score(0.6)}}))
    monkeypatch.setenv("STUDIO_FAKE_REPLIES", str(path))
    FAKE.reset()
    schema = {"type": "object"}

    def ask(prompt):
        return FAKE.complete(Request(feature="evals.score", system="Judge.", prompt=prompt, model="fake:judge",
                                     schema=schema), None).data["criteria"][0]["score"]
    assert ask("case 1 (candidate)") == 0.9
    assert ask(["case 1 ", Untrusted(text="(live)", source="output")]) == 0.6
    assert ask([Untrusted(text="case 2 (candidate)", source="output")]) == 0.9
    FAKE.reset()
