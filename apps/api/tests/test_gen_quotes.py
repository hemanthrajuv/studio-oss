# SPDX-License-Identifier: AGPL-3.0-or-later
"""6.1 and 6.2: quotes before every run, an explicit yes for paid runs, and the budget as a hard limit."""
import threading
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import (age_quote, jobs_of_quote, make_quote, quote_row, set_budget, spend)
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.generation.providers import registry
from studio.jobs.worker import Worker


@pytest.fixture
def pid(person):
    clear_queue()
    registry.reset()
    yield person.project("Quotes")["id"]
    registry.reset()


def accept(p, qid, **body):
    return p.client.post(f"/api/quotes/{qid}/accept", json=body)


def test_paid_quote_lists_items_and_runs_nothing(person, pid):
    qid = make_quote(person, pid, n=4, price=0.25)
    q = person.client.get(f"/api/quotes/{qid}").json()
    assert q["state"] == "open" and q["needs_yes"] and q["total_usd"] == 1.0
    [item] = q["items"]
    assert item["model_id"] == "mock:image" and item["count"] == 4 and float(item["unit_usd"]) == 0.25
    assert float(item["amount_usd"]) == 1.0 and q["run_count"] == 4
    row = quote_row(person, qid)
    assert 14 * 60 < (row.expires_at - row.created_at).total_seconds() <= 15 * 60 + 1
    assert "Quote required" in q["message"]
    assert jobs_of_quote(person, qid) == []


def test_local_quote_runs_without_a_yes(person, pid):
    qid = make_quote(person, pid, n=2)
    q = person.client.get(f"/api/quotes/{qid}").json()
    assert q["state"] == "accepted" and q["total_usd"] == 0 and q["gpu_seconds"] > 0
    assert q["accepted_via"] == "app" and not q["needs_yes"]
    assert len(jobs_of_quote(person, qid)) == 2


def test_artist_cannot_accept_paid_director_can(person, pid):
    artist = new_member(person, "artist", "Ari")
    director = new_member(person, "director", "Dee")
    qid = make_quote(person, pid, n=1, price=2)
    assert artist.client.get(f"/api/quotes/{qid}").json()["can_accept"] is False
    r = accept(artist, qid)
    assert r.status_code == 403 and r.json()["permission"] == "generation.spend"
    assert "Send it to" in r.json()["detail"]
    r = accept(director, qid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["quote"]["state"] == "accepted" and len(body["job_ids"]) == 1
    assert body["quote"]["accepted_by"] == director.me["user"]["id"] and body["quote"]["accepted_at"]
    assert accept(director, qid).json()["error"] == "quote_accepted"  # a yes counts once


def test_expired_quote_offers_a_fresh_one(person, pid):
    qid = make_quote(person, pid, n=1, price=1)
    age_quote(qid)
    r = accept(person, qid)
    assert r.status_code == 409 and r.json()["error"] == "quote_expired"
    new = r.json()["new_quote_id"]
    assert quote_row(person, qid).state == "expired" and str(quote_row(person, qid).replaced_by) == new
    assert person.client.get(f"/api/quotes/{new}").json()["state"] == "open"
    assert accept(person, new).status_code == 200


def test_price_rise_needs_a_new_yes(person, pid):
    qid = make_quote(person, pid, n=2, price=1)
    with owner_engine().begin() as c:  # the quote was made when the price was lower
        c.execute(text("update quotes set total_usd = 1.20 where id = :q"), {"q": qid})
    r = accept(person, qid)
    assert r.status_code == 409 and r.json()["error"] == "price_changed"
    assert r.json()["old_total_usd"] == 1.2 and r.json()["new_total_usd"] == 2.0
    assert quote_row(person, qid).state == "refused" and jobs_of_quote(person, qid) == []
    assert accept(person, r.json()["new_quote_id"]).status_code == 200


def test_licence_warnings_must_be_acknowledged(person, pid):
    with owner_engine().begin() as c:
        c.execute(text("insert into model_licences (company_id, model_id, research_only) values (:c, 'mock:image', true)"),
                  {"c": person.company_id})
        c.execute(text("update project_usage set intended_use = 'client' where project_id = :p"), {"p": pid})
    artist = new_member(person, "artist", "Ari")
    qid = make_quote(person, pid, n=1)  # free, but with a warning: not run on its own
    q = person.client.get(f"/api/quotes/{qid}").json()
    assert q["state"] == "open" and [w["key"] for w in q["warnings"]] == ["mock:image:research_only"]
    assert accept(artist, qid).status_code == 403
    r = accept(person, qid)
    assert r.status_code == 409 and r.json()["error"] == "warnings_not_acknowledged"
    assert r.json()["missing"] == ["mock:image:research_only"]
    r = accept(person, qid, acknowledged=["mock:image:research_only"])
    assert r.status_code == 200 and r.json()["quote"]["acknowledged"] == ["mock:image:research_only"]


def test_over_budget_names_budget_spent_and_shortfall(person, pid):
    set_budget(person, pid, usd=50)
    spend(person, pid, 46)
    qid = make_quote(person, pid, n=1, price=6)
    q = person.client.get(f"/api/quotes/{qid}").json()
    assert q["budget"]["set"] and q["budget"]["remaining_usd"] == 4.0 and q["budget"]["would_exceed"]
    r = accept(person, qid)
    assert r.status_code == 409 and r.json()["error"] == "over_budget"
    d = r.json()["detail"]
    assert "$50.00" in d and "$46.00" in d and "$2.00 short" in d and "project budget" in d
    assert r.json()["budget"] == {"scope": "project", "metric": "credits", "planned": 50.0, "spent": 46.0,
                                  "reserved": 0.0, "shortfall": 2.0}
    assert quote_row(person, qid).state == "open" and jobs_of_quote(person, qid) == []
    assert accept(person, make_quote(person, pid, n=1, price=4)).status_code == 200  # exactly fits


def test_no_budget_set(person, pid):
    qid = make_quote(person, pid, n=3, price=100)
    q = person.client.get(f"/api/quotes/{qid}").json()
    assert q["budget"]["set"] is False and q["budget"]["message"] == "No budget is set for this project."
    assert accept(person, qid).status_code == 200


def test_concurrent_accepts_cannot_pass_the_budget_together(person, pid):
    from conftest import Person
    set_budget(person, pid, usd=10)
    a, b = make_quote(person, pid, n=1, price=6), make_quote(person, pid, n=1, price=6)
    twin = Person(email=person.email)  # a second browser for the same owner
    assert twin.signin().status_code == 200
    results = {}
    barrier = threading.Barrier(2)

    def go(p, qid):
        barrier.wait()
        results[qid] = accept(p, qid)

    threads = [threading.Thread(target=go, args=(person, a)), threading.Thread(target=go, args=(twin, b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(r.status_code for r in results.values())
    assert codes == [200, 409], {k: r.text for k, r in results.items()}
    refused = next(r for r in results.values() if r.status_code == 409).json()
    assert refused["error"] == "over_budget" and refused["budget"]["reserved"] == 6.0


def test_actual_cost_recorded_against_quote_and_reservation_released(person, pid):
    set_budget(person, pid, usd=10)
    qid = make_quote(person, pid, n=1, price=6)
    assert accept(person, qid).status_code == 200
    [(job_id, _, _)] = jobs_of_quote(person, qid)
    Worker(["gen"]).run(claim_until("gen", job_id))
    q = person.client.get(f"/api/quotes/{qid}").json()
    [run] = q["runs"]
    assert run["state"] == "succeeded" and run["cost_usd"] == 6.0 and q["total_usd"] == 6.0
    with tenant_session(person.company_id) as db:
        spent = db.execute(text("select sum(cost_usd) from usage_events where project_id = :p"), {"p": pid}).scalar()
    assert float(spent) == 6.0
    # the run finished, so nothing is held any more: $4 left fits a $4 quote, not a $5 one
    assert accept(person, make_quote(person, pid, n=1, price=5)).json()["error"] == "over_budget"
    assert accept(person, make_quote(person, pid, n=1, price=4)).status_code == 200


def test_other_tenant_cannot_see_or_accept(person, other, pid):
    qid = make_quote(person, pid, n=1, price=1)
    assert other.client.get(f"/api/quotes/{qid}").status_code == 404
    assert accept(other, qid).status_code == 404
    assert accept(person, str(uuid.uuid4())).status_code == 404
