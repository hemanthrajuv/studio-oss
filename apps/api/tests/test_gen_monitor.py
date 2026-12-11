# SPDX-License-Identifier: AGPL-3.0-or-later
"""9.1: the project job monitor: list with filters and targets, real errors, live events, retry and cancel."""
import asyncio
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import pass_gate_d, scene_12b, set_models
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from studio.db import tenant_session
from studio.generation import presets
from studio.generation.providers import registry
from studio.jobs.worker import Worker

CUDA = "CUDA out of memory. Tried to allocate 2.25 GiB (GPU 0; 23.65 GiB total capacity)"
FAILING = {"mock_price_usd": 0.5, "mock_fail": CUDA, "mock_charged": True}


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    registry.reset()


def run_jobs(person, qid):
    for job_id, _state, _ in jobs_of_quote(person, qid):
        Worker(["gen"]).run(claim_until("gen", job_id))


def quote(person, s, n=1):
    r = person.client.post(f"/api/shots/{s.shot_id}/keyframes/quote", json={"count": n})
    assert r.status_code == 201, r.text
    return r.json()["quote"]


def failed_paid_job(person, s):
    set_models(person, draft_params=FAILING)
    q = quote(person, s)
    assert person.client.post(f"/api/quotes/{q['id']}/accept", json={}).status_code == 200
    run_jobs(person, q["id"])
    set_models(person)
    [(job_id, state, _)] = jobs_of_quote(person, q["id"])
    assert state == "failed"
    return str(job_id), q


def jobs(person, s, **params):
    r = person.client.get(f"/api/projects/{s.project_id}/jobs", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_failed_filter_and_verbatim_error(person, s):
    ok = quote(person, s)  # free: runs at once
    run_jobs(person, ok["id"])
    job_id, q = failed_paid_job(person, s)
    every = jobs(person, s)
    assert [j["state"] for j in every] == ["failed", "succeeded"]  # newest first
    [f] = jobs(person, s, state="failed")
    assert f["id"] == job_id and f["error"] == CUDA and f["attempts"] == 1
    assert f["quote_id"] == q["id"] and f["cost_usd"] == 0.5 and f["charged"] is True
    assert f["target"]["kind"] == "keyframe" and f["target"]["shot_code"] == "12B" and f["target"]["tier"] == "draft"
    assert f["created_by"]["name"] and f["can_retry"] and not f["can_cancel"]
    done = jobs(person, s, state="succeeded")[0]
    assert done["outputs"] and done["target"]["keyframe_id"]
    # the keyframe row shows the failure too
    ks = person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()
    assert any(k["state"] == "failed" and k["error"] == CUDA for k in ks)


def test_paid_retry_returns_a_quote_linked_to_the_failed_run(person, s):
    job_id, old_q = failed_paid_job(person, s)
    failed = jobs(person, s, state="failed")[0]
    r = person.client.post(f"/api/projects/{s.project_id}/jobs/{job_id}/retry")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["started"] is False and body["quote"]["state"] == "open" and body["quote"]["total_usd"] == 0.5
    new_q = body["quote"]["id"]
    assert jobs_of_quote(person, new_q) == []  # nothing runs before the yes
    with tenant_session(person.company_id) as db:
        assert str(db.execute(text("select retry_of from quotes where id = :q"), {"q": new_q}).scalar()) == failed["run_id"]
    assert person.client.post(f"/api/quotes/{new_q}/accept", json={}).status_code == 200
    [(new_job, _, _)] = jobs_of_quote(person, new_q)
    row = next(j for j in jobs(person, s) if j["id"] == str(new_job))
    assert row["retry_of"] == failed["run_id"] and row["target"]["keyframe_id"] == failed["target"]["keyframe_id"]
    # the same keyframe runs again rather than a new version appearing
    ks = person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()
    assert len(ks) == 1 and ks[0]["state"] == "queued"


def test_free_retry_starts_at_once(person, s):
    set_models(person, draft_params={"mock_fail": "boom", "mock_charged": True})
    q = quote(person, s)
    run_jobs(person, q["id"])
    set_models(person)
    [(job_id, state, _)] = jobs_of_quote(person, q["id"])
    assert state == "failed"
    r = person.client.post(f"/api/projects/{s.project_id}/jobs/{job_id}/retry")
    assert r.status_code == 201 and r.json()["started"] is True and r.json()["quote"]["state"] == "accepted"


def test_cancel_and_retry_rights(person, s):
    producer = new_member(person, "producer", "Paula")
    artist = new_member(person, "artist", "Arlo")
    set_models(person, draft_params={"mock_price_usd": 0.5})
    q = quote(person, s)
    assert person.client.post(f"/api/quotes/{q['id']}/accept", json={}).status_code == 200
    [(job_id, state, _)] = jobs_of_quote(person, q["id"])
    assert state == "queued"
    url = f"/api/projects/{s.project_id}/jobs/{job_id}"
    r = artist.client.post(f"{url}/cancel")
    assert r.status_code == 403 and r.json()["permission"] == "jobs.manage"
    assert not next(j for j in jobs(artist, s) if j["id"] == str(job_id))["can_cancel"]
    assert person.client.post(f"{url}/retry").status_code == 409  # still queued
    r = producer.client.post(f"{url}/cancel")
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    assert producer.client.post(f"{url}/cancel").status_code == 409
    assert artist.client.post(f"{url}/retry").status_code == 403
    r = person.client.post(f"{url}/retry")  # the starter may retry; paid, so a quote waits for a yes
    assert r.status_code == 201 and r.json()["quote"]["state"] == "open"
    assert person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()[0]["state"] == "cancelled"
    assert person.client.post(f"/api/quotes/{r.json()['quote']['id']}/accept", json={}).status_code == 200
    assert person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()[0]["state"] == "queued"


def test_other_tenant_gets_404(person, other, s):
    job_id, _ = failed_paid_job(person, s)
    assert other.client.post(f"/api/projects/{s.project_id}/jobs/{job_id}/retry").status_code == 404
    assert other.client.post(f"/api/projects/{s.project_id}/jobs/{job_id}/cancel").status_code == 404
    assert other.client.get(f"/api/projects/{s.project_id}/jobs").status_code == 404
    # nor through their own project
    theirs = other.project("Theirs")["id"]
    assert other.client.post(f"/api/projects/{theirs}/jobs/{job_id}/retry").status_code == 404


def test_project_events_stream(person, s):
    from studio.generation.monitor_routes import project_events
    q = quote(person, s)
    run_jobs(person, q["id"])
    [(job_id, _, _)] = jobs_of_quote(person, q["id"])

    class Gone:
        async def is_disconnected(self):
            return True

    async def collect():
        return [e async for e in project_events(Gone(), uuid.UUID(s.project_id), uuid.UUID(person.company_id), 0)]

    events = asyncio.run(collect())
    import json
    assert events[0]["event"] == "ready" and json.loads(events[0]["data"]) == {"after": 0}
    events = events[1:]
    states = [json.loads(e["data"]) for e in events if e["event"] == "state"]
    assert {d["job_id"] for d in states} == {str(job_id)}
    assert [d["state"] for d in states][-1] == "succeeded" and states[-1]["job_state"] == "succeeded"
    assert [int(e["id"]) for e in events] == sorted(int(e["id"]) for e in events)
    client = new_member(person, "client", "Cleo")
    assert client.client.get(f"/api/projects/{s.project_id}/jobs/events").status_code in (403, 404)
