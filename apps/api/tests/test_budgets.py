# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 5: budgets (5.1) and planned-vs-spent, alerts and check() (5.2)."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from peoplehelpers import new_member
from projecthelpers import activity_rows, stage
from studio import usage
from studio.db import owner_engine, tenant_session
from studio.projects import budgets


def spend(person, project, usd, *, kind=None, gpu_seconds=0):
    with tenant_session(person.company_id) as db:
        return usage.record(db, company_id=person.company_id, project_id=project["id"], source="llm",
                            provider="fake", model="fake-1", cost_usd=usd, gpu_seconds=gpu_seconds,
                            ref_kind="test", ref_id=uuid.uuid4(), stage_kind=kind)


def put(who, project, **body):
    return who.client.put(f"/api/projects/{project['id']}/budget", json={"credits_usd": None, "gpu_hours": None, **body})


def budget_notes(who) -> list[dict]:
    return [n for n in who.client.get("/api/notifications").json()["items"] if n["kind"] == "budget"]


@pytest.fixture
def team(person):
    producer = new_member(person, "producer", "Paula")
    director = new_member(person, "director", "Daniel")
    artist = new_member(person, "artist", "Ana")
    return person, producer, director, artist, person.project("Night Swim")


# --- 5.1 -----------------------------------------------------------------------------------------

def test_set_and_raise_keeps_history(team):
    owner, producer, director, artist, project = team
    assert put(producer, project, credits_usd=100).status_code == 200
    r = put(producer, project, credits_usd=150, gpu_hours=10)
    assert r.status_code == 200, r.text
    assert r.json()["project"]["planned_usd"] == 150 and r.json()["project"]["planned_gpu_hours"] == 10
    assert r.json()["project"]["set_by_name"] == "Paula"
    h = director.client.get(f"/api/projects/{project['id']}/budget/history").json()
    assert [x["credits_usd"] for x in h] == [150, 100]
    assert sum(1 for a in activity_rows(project["id"]) if a["item_type"] == "budget") == 2
    with owner_engine().connect() as c:  # append-only for the app role
        grants = {r[0] for r in c.execute(text(
            "select privilege_type from information_schema.role_table_grants "
            "where table_name = 'budgets' and grantee = 'studio_app'"))}
    assert grants == {"SELECT", "INSERT"}


def test_permissions(team):
    owner, producer, director, artist, project = team
    r = artist.client.get(f"/api/projects/{project['id']}/budget")
    assert r.status_code == 403 and r.json()["permission"] == "budget.view"
    assert director.client.get(f"/api/projects/{project['id']}/budget").status_code == 200
    r = put(director, project, credits_usd=5)
    assert r.status_code == 403 and r.json()["permission"] == "budget.edit"


def test_solo_owner_can_view_and_set(person):
    project = person.project("Solo")
    assert person.client.get(f"/api/projects/{project['id']}/budget").status_code == 200
    assert put(person, project, credits_usd=20).status_code == 200


def test_stage_budget_spend_and_other(team):
    owner, producer, _, _, project = team
    script = stage(owner, project["id"], "script")
    put(producer, project, credits_usd=100)
    put(producer, project, stage_id=script["id"], credits_usd=40)
    spend(owner, project, 10, kind="script")
    spend(owner, project, 5, kind="not-a-stage")
    spend(owner, project, 2, gpu_seconds=7200)
    b = producer.client.get(f"/api/projects/{project['id']}/budget").json()
    assert b["project"]["spent_usd"] == 17 and b["project"]["remaining_usd"] == 83
    assert b["project"]["spent_gpu_hours"] == 2 and b["project"]["percent_usd"] == 17
    assert [(s["name"], s["spent_usd"], s["percent_usd"]) for s in b["stages"]] == [("Script", 10, 25)]
    assert b["other"]["spent_usd"] == 7 and b["other"]["stage_id"] is None
    assert put(producer, project, stage_id=str(uuid.uuid4()), credits_usd=1).status_code == 422


# --- 5.2 -----------------------------------------------------------------------------------------

def test_threshold_notifies_once(team):
    owner, producer, director, artist, project = team
    put(producer, project, credits_usd=100)
    spend(owner, project, 78)
    assert budget_notes(producer) == []
    spend(owner, project, 4)  # 82%
    notes = budget_notes(producer)
    assert len(notes) == 1 and "82%" in notes[0]["text"] and notes[0]["link"] == f"/p/{project['id']}/budget"
    assert len(budget_notes(owner)) == 1
    assert budget_notes(director) == [] and budget_notes(artist) == []
    spend(owner, project, 3)  # 85%: nothing new
    assert len(budget_notes(producer)) == 1
    spend(owner, project, 20)  # 105%: the 100 threshold fires once
    notes = budget_notes(producer)
    assert len(notes) == 2 and "over" in notes[0]["text"]


def test_raised_budget_can_alert_again(team):
    owner, producer, *_, project = team
    put(producer, project, credits_usd=10)
    spend(owner, project, 9)
    put(producer, project, credits_usd=11)  # a new budget row: its thresholds are fresh
    spend(owner, project, 0.01)
    assert len(budget_notes(producer)) == 2


def test_check_reports_exceed_by(team):
    owner, producer, *_, project = team
    script = stage(owner, project["id"], "script")
    put(producer, project, credits_usd=100)
    put(producer, project, stage_id=script["id"], credits_usd=30)
    spend(owner, project, 20, kind="script")
    with tenant_session(owner.company_id) as db:
        ok = budgets.check(db, uuid.UUID(project["id"]), "script", credits=5)
        over = budgets.check(db, uuid.UUID(project["id"]), "script", credits=30)
        free = budgets.check(db, uuid.UUID(project["id"]), "edit", credits=30)
    assert ok["would_exceed"] is False and ok["remaining"]["credits"] == Decimal("10")
    assert over["would_exceed"] and over["by"]["credits"] == Decimal("20") and over["exceeds"]["credits"] == "stage"
    assert free["would_exceed"] is False and free["remaining"]["credits"] == Decimal("80")


def test_usage_resolves_stage_kind(team):
    owner, _, _, _, project = team
    eid = spend(owner, project, 1, kind="script")
    with owner_engine().connect() as c:
        sid = c.execute(text("select stage_id from usage_events where id = :e"), {"e": eid}).scalar()
    assert str(sid) == stage(owner, project["id"], "script")["id"]


def test_failing_hook_keeps_the_usage_entry(team, monkeypatch):
    owner, *_, project = team
    def boom(db, project_id, stage_id):
        raise RuntimeError("hook broke")
    monkeypatch.setattr(usage, "AFTER_RECORD", [*usage.AFTER_RECORD, boom])
    eid = spend(owner, project, 1)
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from usage_events where id = :e"), {"e": eid}).scalar() == 1
