# SPDX-License-Identifier: AGPL-3.0-or-later
"""Usage ledger and spend (specs/usage-and-spend)."""
import csv
import datetime as dt
import io
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from invitehelpers import invite, join
from jobhelpers import claim_until, clear_queue, enqueue
from studio import usage
from studio.db import tenant_session
from studio.jobs.worker import Worker
from studio.llm import LLMError, gateway
from studio.llm.fake import FAKE
from studio.usage.models import UsageEvent


@pytest.fixture(autouse=True)
def _clean(database):
    FAKE.reset()
    clear_queue()
    yield
    clear_queue()
    FAKE.reset()


def entries(company_id, **where):
    with tenant_session(company_id) as db:
        q = db.query(UsageEvent)
        for k, v in where.items():
            q = q.filter(getattr(UsageEvent, k) == v)
        rows = q.order_by(UsageEvent.at).all()
        db.expunge_all()
        return rows


def add(person, cost, *, user=None, project=None, model="claude-opus-5-5", gpu=0, at=None, source="llm"):
    with tenant_session(person.company_id) as db:
        return usage.record(db, company_id=person.company_id, source=source, provider="fake", model=model,
                            cost_usd=cost, gpu_seconds=gpu, project_id=project, user_id=user, at=at,
                            ref_kind="test", ref_id=uuid.uuid4())


# --- 4.1 append-only ------------------------------------------------------------------------

def test_app_role_cannot_update_or_delete_usage(person):
    entry = add(person, "0.10")
    for sql in ("update usage_events set cost_usd = 0 where id = :id", "delete from usage_events where id = :id"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with tenant_session(person.company_id) as db:
                db.execute(text(sql), {"id": entry})
    [row] = entries(person.company_id, id=entry)
    assert row.cost_usd == Decimal("0.10")


def test_usage_is_isolated_per_company(person, other):
    add(person, "1")
    assert entries(other.company_id) == []


# --- 4.2 recording ---------------------------------------------------------------------------

def test_job_model_call_records_its_starter(person):
    project = person.project()
    FAKE.reply("demo.write", text="A line.", cost_usd=0.04)
    user_id = uuid.UUID(person.me["user"]["id"])
    job_id = enqueue(person, "demo.write", {"prompt": "x", "model": "claude-haiku-5-5"}, project_id=project["id"],
                     created_by=user_id)
    Worker(["llm"]).run(claim_until("llm", job_id))
    [e] = entries(person.company_id, source="llm")
    assert (e.user_id, str(e.project_id), e.model, e.cost_usd, e.ok) == (
        user_id, project["id"], "claude-haiku-5-5", Decimal("0.04"), True)
    assert e.ref_kind == "model_call" and e.provider == "fake"
    with tenant_session(person.company_id) as db:
        call = db.execute(text("select id, job_id from model_calls where id::text = :r"), {"r": e.ref_id}).one()
    assert call.job_id == job_id


def test_inline_call_records_the_principal(person):
    user_id = person.me["user"]["id"]
    gateway.complete(feature="t.inline", agent="demo", system="s", prompt="p", model="claude-opus-5-5",
                     company_id=person.company_id, user_id=user_id)
    [e] = entries(person.company_id)
    assert str(e.user_id) == user_id and e.project_id is None and e.cost_usd == 0


def test_failed_but_charged_call_is_recorded(person):
    FAKE.reply("t.fail", error="model overloaded", cost_usd=0.02)
    with pytest.raises(LLMError):
        gateway.complete(feature="t.fail", agent="demo", system="s", prompt="p", model="claude-opus-5-5",
                         company_id=person.company_id, user_id=person.me["user"]["id"])
    [e] = entries(person.company_id)
    assert e.ok is False and e.cost_usd == Decimal("0.02")


def test_retried_write_is_a_no_op(person):
    ref = uuid.uuid4()
    kw = dict(company_id=person.company_id, source="llm", provider="fake", model="m", cost_usd="0.5",
              ref_kind="model_call", ref_id=ref)
    with tenant_session(person.company_id) as db:
        first = usage.record(db, **kw)
        assert first is not None
        assert usage.record(db, **kw) is None
    assert len(entries(person.company_id)) == 1


def test_correction_adds_a_negative_entry(person):
    original = add(person, "0.30", user=person.me["user"]["id"], model="gen-x", source="generation")
    with tenant_session(person.company_id) as db:
        fix = usage.correct(db, original, cost_usd="-0.30", ref_kind="refund", ref_id="prov-123")
        with pytest.raises(usage.UsageError):
            usage.correct(db, original, cost_usd="0.30")
        with pytest.raises(usage.UsageError):
            usage.correct(db, fix, cost_usd="-0.01")
    orig, corr = entries(person.company_id, id=original)[0], entries(person.company_id, id=fix)[0]
    assert orig.cost_usd == Decimal("0.30") and orig.corrects_id is None
    assert corr.cost_usd == Decimal("-0.30") and corr.corrects_id == original
    assert (corr.user_id, corr.model, corr.source) == (orig.user_id, orig.model, orig.source)


# --- 4.3 reports -----------------------------------------------------------------------------

@pytest.fixture
def team(person):
    """An owner, a producer and an artist, two projects, and spend by each of them."""
    producer, artist = join(person, "producer"), join(person, "artist")
    p1, p2 = person.project("One"), person.project("Two")
    ids = {k: v.me["user"]["id"] for k, v in (("owner", person), ("producer", producer), ("artist", artist))}
    add(person, "1.00", user=ids["owner"], project=p1["id"], model="opus")
    add(person, "0.50", user=ids["artist"], project=p1["id"], model="haiku", gpu=3600)
    add(person, "0.25", user=ids["artist"], project=p2["id"], model="opus")
    add(person, "2.00", user=ids["producer"], project=p2["id"], model="comfy", gpu=1800, source="generation")
    add(person, "0.05", user=None, project=None, model="haiku")
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=60)
    add(person, "9.00", user=ids["owner"], project=p1["id"], model="opus", at=old)  # outside the default range
    return {"owner": person, "producer": producer, "artist": artist, "p1": p1, "p2": p2, "ids": ids}


def test_group_totals_add_up(team):
    owner = team["owner"]
    for group_by in ("person", "project", "model"):
        r = owner.client.get(f"/api/spend?group_by={group_by}")
        assert r.status_code == 200, r.text
        rep = r.json()
        assert rep["total"]["cost_usd"] == pytest.approx(3.80)
        assert rep["total"]["gpu_hours"] == pytest.approx(1.5) and rep["total"]["entries"] == 5
        assert sum(g["cost_usd"] for g in rep["groups"]) == pytest.approx(rep["total"]["cost_usd"])
        assert sum(g["entries"] for g in rep["groups"]) == 5
        assert len(rep["entries"]) == 5 and not rep["entries_truncated"]
    by_person = {g["label"]: g["cost_usd"] for g in owner.client.get("/api/spend?group_by=person").json()["groups"]}
    assert by_person == pytest.approx({owner.name: 1.0, "New artist": 0.75, "New producer": 2.0,
                                       "No one (system)": 0.05})
    rep = owner.client.get("/api/spend").json()
    assert rep["group_by"] == "project" and rep["groupings"] == ["person", "project", "model"]


def test_date_range_and_filters(team):
    owner, p1 = team["owner"], team["p1"]
    today = dt.datetime.now(dt.UTC).date()
    wide = owner.client.get(f"/api/spend?from={today - dt.timedelta(days=90)}&to={today}").json()
    assert wide["total"]["cost_usd"] == pytest.approx(12.80)
    f = owner.client.get(f"/api/spend?project_id={p1['id']}").json()
    assert f["total"]["cost_usd"] == pytest.approx(1.50) and {e["project"] for e in f["entries"]} == {"One"}
    m = owner.client.get(f"/api/spend?model=opus&user_id={team['ids']['artist']}").json()
    assert m["total"]["cost_usd"] == pytest.approx(0.25)
    assert owner.client.get(f"/api/spend?from={today}&to={today - dt.timedelta(days=1)}").status_code == 422


def test_csv_export(team):
    owner, p1 = team["owner"], team["p1"]
    r = owner.client.get(f"/api/spend.csv?project_id={p1['id']}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["time", "person", "project", "source", "provider", "model", "cost_usd", "gpu_seconds",
                       "ok", "ref"]
    assert len(rows) == 3 and {row[2] for row in rows[1:]} == {"One"}
    assert sorted(row[6] for row in rows[1:]) == ["0.500000", "1.000000"]


def test_artist_sees_own_usage_only(team):
    artist = team["artist"]
    r = artist.client.get("/api/me/usage")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["total"]["cost_usd"] == pytest.approx(0.75)
    assert {e["user_id"] for e in rep["entries"]} == {team["ids"]["artist"]}
    assert "person" not in rep["groupings"]
    for path in ("/api/spend", "/api/spend.csv"):
        r = artist.client.get(path)
        assert r.status_code == 403 and r.json()["permission"] == "spend.view_all"


def test_producer_sees_report_client_sees_nothing(team):
    assert team["producer"].client.get("/api/spend").status_code == 200
    client = join(team["owner"], "client", project_id=team["p1"]["id"])
    assert client.client.get("/api/me/usage").status_code == 403
    assert client.client.get("/api/spend").status_code == 403


def test_solo_report_has_no_person_grouping(person):
    add(person, "0.10", user=person.me["user"]["id"])
    rep = person.client.get("/api/spend").json()
    assert rep["groupings"] == ["project", "model"] and rep["group_by"] == "project"
    invite(person)  # one pending invitation makes it a team
    assert "person" in person.client.get("/api/spend").json()["groupings"]


def test_csv_cells_never_run_as_formulas(person):
    project = person.project("=HYPERLINK(\"http://evil\")")
    add(person, "0.10", project=project["id"], model="+cmd", user=person.me["user"]["id"])
    rows = list(csv.reader(io.StringIO(person.client.get("/api/spend.csv").text)))
    assert rows[1][2] == "'=HYPERLINK(\"http://evil\")" and rows[1][5] == "'+cmd"
    assert rows[1][6] == "0.100000"
