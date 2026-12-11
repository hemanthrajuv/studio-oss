# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 7.1: the whole path on the mock provider and the fake adapter, through the routes and workers.

candidate vs live eval run (a tie, so no eval win) → arena pool → 30 votes from three voters → significant win →
promote on the arena evidence → `library publish` makes it the next live library version → the offline harness
records it (mock provider, fake judge) and replays it green. No real model is called anywhere.
"""
import json
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from peoplehelpers import new_member, uid
from studio import library
from studio.arena import service
from studio.config import get_settings
from studio.db import owner_engine
from studio.evals import offline
from studio.library import loader, tool
from studio.library.publish import publish
from studio.library.schema import jtext
from studio.llm.fake import FAKE
from test_learning_loop import CRITERIA, KEY, MOCK, VARS, _work, s  # noqa: F401  (s is a fixture)

CASES = 10


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A writable copy of the repository library with an image eval set on keyframe.still."""
    rows = tool.load_rows(tool.library_dir())
    rows["eval_sets"].append({"key": "stills-e2e", "title": "Stills", "prompt_key": KEY,
                              "rubric_key": "keyframe-basics", "description": None})
    rows["eval_cases"] += [{"id": str(uuid.uuid4()), "set_key": "stills-e2e", "number": n + 1,
                            "inputs": jtext({"variables": {**VARS, "subject": f"Nell {n}"}, "seed": 10 + n}),
                            "expected_verdict": "approved", "media": jtext([]), "note": None,
                            "created_at": "2026-12-11T00:00:00Z"} for n in range(3)]
    d = tmp_path / "library"
    tool.save(rows, d)
    monkeypatch.setenv("STUDIO_LIBRARY_PATH", str(tool.sqlite_path(d)))
    monkeypatch.setenv("STUDIO_JUDGE_MODEL", "judge-model-x")
    library.clear_cache()
    loader.clear_cache()
    yield d
    library.clear_cache()
    loader.clear_cache()


def _work_all(pool):
    with owner_engine().connect() as c:
        ids = c.execute(text("select id from jobs where pool = :p and state = 'queued' order by created_at"),
                        {"p": pool}).scalars().all()
    for j in ids:
        _work(pool, j)


def test_arena_win_to_promotion_to_library_to_offline_replay(lib, person, s):
    judged = {"criteria": [{"key": k, "score": 0.8, "note": "", "failed_tiles": []} for k in CRITERIA], "notes": ""}
    FAKE.reply("evals.score", data=judged)

    # 1. a candidate and a tied eval run on the mock provider
    r = person.client.post(f"/api/prompts/{KEY}/versions", json={
        "text": "{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}}, never into the lens. "
                "{{setting}}. {{light}}.", "why": "Keep her eyes off the lens."})
    assert r.status_code == 201, r.text
    cand = r.json()["id"]
    r = person.client.post("/api/eval-sets", json={"name": "lens", "prompt_key": KEY, "rubric_key": "keyframe-basics"})
    set_id = r.json()["id"]
    for i in range(CASES):
        assert person.client.post(f"/api/eval-sets/{set_id}/cases", json={
            "variables": {**VARS, "subject": f"Nell {i}"},
            "inputs": {"seed": 10 + i, "width": 64, "height": 64}}).status_code == 201
    q = person.client.post("/api/evals/quote", json={"prompt_key": KEY, "candidate_version_id": cand,
                                                     "eval_set": set_id, "project_id": s.project_id,
                                                     "model_id": MOCK}).json()
    run_id = person.client.post("/api/evals/runs", json={"quote_id": q["quote_id"]}).json()["id"]
    for job_id, _state, _ in jobs_of_quote(person, q["quote_id"]):
        _work("gen", job_id)
    with owner_engine().connect() as c:
        _work("llm", c.execute(text("select job_id from eval_runs where id = :r"), {"r": run_id}).scalar())
    run = person.client.get(f"/api/evals/runs/{run_id}").json()
    assert run["status"] == "done" and run["won"] is False
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json={})
    assert r.status_code == 409 and r.json()["error"] == "eval_required"

    # 2. an arena pool on the run, voted by three people
    r = person.client.post("/api/arena/pools", json={"source": "eval_run", "source_ref": run_id})
    assert r.status_code == 201, r.text
    pool = r.json()["id"]
    _work_all("render")
    assert person.client.get(f"/api/arena/pools/{pool}").json()["battles"] == CASES
    voters = [person, new_member(person, "director", "Dee Rector"), new_member(person, "artist", "Ari Tist")]
    for v in voters:
        while (b := v.client.get("/api/arena/next", params={"pool": pool})).status_code == 200:
            bid = b.json()["battle_id"]
            side = "left" if service.shown_left(bid, uid(v)) == "a" else "right"   # a = the candidate
            assert v.client.post(f"/api/arena/battles/{bid}/vote", json={"choice": side}).status_code == 201
    _work_all("llm")
    p = person.client.get(f"/api/arena/pools/{pool}").json()
    assert p["decisive_votes"] == 3 * CASES and p["voters"] == 3
    assert p["ratings"][0]["ref_id"] == cand and p["significance"][0]["significant"], p["significance"]

    # 3. promotion on the arena evidence
    r = person.client.post(f"/api/prompts/{KEY}/versions/{cand}/promote", json={})
    assert r.status_code == 200, r.text
    with owner_engine().connect() as c:
        ev = c.execute(text("select evidence from prompt_promotions where company_id = :c and to_version_id = :v"),
                       {"c": person.company_id, "v": cand}).scalar()
    assert ev["arena_pool_id"] == pool and ev["arena"]["decisive_votes"] == 3 * CASES

    # 4. publish to the library as the new live version, then record and replay it offline
    msg = publish(KEY, cand, company=person.company_id, database_url=get_settings().owner_url, directory=lib,
                  live=True)
    loader.clear_cache()
    newest = loader.load(tool.sqlite_path(lib)).live_prompt_version(KEY)
    assert newest.evidence["via"] == "arena" and f"v{newest.number}" in msg
    FAKE.reset()
    FAKE.reply(offline.JUDGE_FEATURE, data=judged)
    missing = offline.run(sets=["stills-e2e"], directory=lib)
    assert missing[0].status in ("missing_recording", "no_baseline"), missing[0]
    assert offline.record(sets=["stills-e2e"], provider_id="mock", yes=True, directory=lib, adapter=FAKE,
                          out=lambda _: None) is not None
    loader.clear_cache()
    (res,) = offline.run(sets=["stills-e2e"], directory=lib)
    assert res.ok and res.version == f"v{newest.number}", offline.summary([res])

    # no real model: pictures came from the mock provider (the quote) and every LLM call went to the fake adapter
    assert {i["model_id"] for i in q["items"]} == {MOCK}
    assert {c.feature for c in FAKE.calls} == {offline.JUDGE_FEATURE}
    assert person.company_id not in json.dumps(newest.evidence)
