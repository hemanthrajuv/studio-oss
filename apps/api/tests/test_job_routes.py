# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job routes and the SSE progress stream (specs/jobs: live progress)."""
import json

import pytest

from jobhelpers import clear_queue, job_row, wait_for
from studio.jobs.worker import Worker


@pytest.fixture(autouse=True)
def _clean(database):
    clear_queue()
    yield
    clear_queue()


def read_sse(response) -> list[dict]:
    events, cur = [], {}
    for line in response.iter_lines():
        if not line:
            if "data" in cur:
                cur["data"] = json.loads(cur["data"])
                events.append(cur)
            cur = {}
        elif not line.startswith(":"):
            key, _, value = line.partition(":")
            cur[key] = value[1:] if value.startswith(" ") else value
    return events


def start(person, project_id, kind="demo.echo", **input):
    return person.client.post(f"/api/projects/{project_id}/jobs", json={"kind": kind, "input": input})


def test_start_and_read_job(person):
    p = person.project()
    r = start(person, p["id"], steps=2, delay=0)
    assert r.status_code == 201, r.text
    job = r.json()
    assert (job["kind"], job["pool"], job["state"], job["project_id"]) == ("demo.echo", "llm", "queued", p["id"])
    assert person.client.get(f"/api/jobs/{job['id']}").json()["id"] == job["id"]


def test_only_api_kinds_and_valid_input(person):
    p = person.project()
    assert start(person, p["id"], kind="demo.flaky").status_code == 400
    assert start(person, p["id"], kind="no.such").status_code == 400
    r = start(person, p["id"], steps=500)
    assert r.status_code == 400 and "steps" in r.json()["detail"]


def test_stream_progress_and_final_state(person):
    p = person.project()
    job = start(person, p["id"], message="live text", steps=3, delay=0.2).json()
    with Worker(["llm"], poll=0.05):
        with person.client.stream("GET", f"/api/jobs/{job['id']}/events") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["x-accel-buffering"] == "no"
            events = read_sse(r)
    kinds = [e["event"] for e in events]
    assert kinds[0] == "state" and events[0]["data"] == {"state": "queued"}
    assert [e["data"]["message"] for e in events if e["event"] == "progress"] == \
        ["Step 1 of 3", "Step 2 of 3", "Step 3 of 3"]
    assert "".join(e["data"]["chunk"] for e in events if e["event"] == "text").strip() == "live text"
    assert events[-1]["event"] == "state" and events[-1]["data"]["state"] == "succeeded"
    assert events[-1]["data"]["result"]["echo"] == "live text"
    ids = [int(e["id"]) for e in events]
    assert ids == sorted(ids)


def test_replay_after_last_event_id(person):
    p = person.project()
    job = start(person, p["id"], steps=2, delay=0).json()
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job["id"]).state == "succeeded")
    with person.client.stream("GET", f"/api/jobs/{job['id']}/events") as r:
        everything = read_sse(r)
    cut = everything[2]["id"]
    with person.client.stream("GET", f"/api/jobs/{job['id']}/events", headers={"Last-Event-ID": cut}) as r:
        rest = read_sse(r)
    assert [e["id"] for e in rest] == [e["id"] for e in everything[3:]]
    with person.client.stream("GET", f"/api/jobs/{job['id']}/events?after={cut}") as r:
        assert [e["id"] for e in read_sse(r)] == [e["id"] for e in rest]


def test_cancel_route(person):
    p = person.project()
    job = start(person, p["id"]).json()
    r = person.client.post(f"/api/jobs/{job['id']}/cancel")
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    assert person.client.post(f"/api/jobs/{job['id']}/cancel").status_code == 409
    with person.client.stream("GET", f"/api/jobs/{job['id']}/events") as r:
        events = read_sse(r)
    assert events[-1]["data"]["state"] == "cancelled"


def test_another_tenant_gets_404(person, other):
    p = person.project()
    job = start(person, p["id"]).json()
    assert other.client.get(f"/api/jobs/{job['id']}").status_code == 404
    assert other.client.get(f"/api/jobs/{job['id']}/events").status_code == 404
    assert other.client.post(f"/api/jobs/{job['id']}/cancel").status_code == 404
    assert start(other, p["id"]).status_code == 404
    assert job_row(person, job["id"]).state == "queued"
