# SPDX-License-Identifier: AGPL-3.0-or-later
"""Invitations (specs/invitations): create, list, revoke, preview and accept by token."""
import hashlib
import uuid

import pytest
from sqlalchemy import text

from conftest import Person
from invitehelpers import invite, join, refresh, token_of
from jobhelpers import claim_until, clear_queue
from studio.db import owner_engine, tenant_session
from studio.db.models import Job
from studio.jobs.worker import Worker
from studio.mail import FAKE_OUTBOX


@pytest.fixture(autouse=True)
def _clean(database):
    FAKE_OUTBOX.reset()
    clear_queue()
    yield
    clear_queue()
    FAKE_OUTBOX.reset()


def expire(invitation_id: str, days_ago: int = 1):
    with owner_engine().begin() as c:
        c.execute(text("update invitations set created_at = now() - make_interval(days => :d + 7), "
                       "expires_at = now() - make_interval(days => :d) where id = :id"),
                  {"d": days_ago, "id": invitation_id})


# --- 2.2 storage ------------------------------------------------------------------------------

def test_raw_token_is_never_stored(person):
    r = invite(person, kind="email", email="ana@example.com")
    assert r.status_code == 201, r.text
    token = token_of(r.json()["link"])
    with owner_engine().begin() as c:
        row = c.execute(text("select token_hash from invitations where id = :id"), {"id": r.json()["id"]}).one()
        assert bytes(row.token_hash) == hashlib.sha256(token.encode()).digest()
        for table in ("invitations", "invitation_acceptances", "jobs", "job_events"):
            dump = c.execute(text(f"select coalesce(string_agg(t::text, ' '), '') from {table} t")).scalar()
            assert token not in dump, f"raw token stored in {table}"
    # the app role can find it only through the lookup function, by hash
    assert person.client.get(f"/api/invitations/by-token/{token}").status_code == 200
    assert person.client.get(f"/api/invitations/by-token/{token[:-2]}xx").status_code == 404


def test_app_role_cannot_see_other_companies_invitations(person, other):
    invite(person)
    with tenant_session(other.company_id) as db:
        assert db.execute(text("select count(*) from invitations")).scalar() == 0


# --- 2.3 create, list, revoke ----------------------------------------------------------------

def test_email_invitation_queues_mail_and_returns_link(person):
    project = person.project("Lighthouse")
    r = invite(person, "artist", kind="email", email="Ana@Example.com", project_id=project["id"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["state"] == "pending" and body["link"].startswith("http") and "/invite/" in body["link"]
    assert body["max_uses"] == 1 and body["role"] == "artist" and body["project_id"] == project["id"]
    with tenant_session(person.company_id) as db:
        job = db.get(Job, uuid.UUID(body["mail_job_id"]))
        assert job.kind == "mail.send" and job.state == "queued"
    listed = person.client.get("/api/invitations").json()
    assert [i["id"] for i in listed] == [body["id"]] and listed[0]["link"] == body["link"]

    Worker(["llm"]).run(claim_until("llm", job.id))
    [msg] = FAKE_OUTBOX.outbox
    assert msg.to.lower() == "ana@example.com" and body["link"] in msg.text and "Lighthouse" in msg.text


def test_link_invitation_defaults(person):
    r = invite(person, "editor", max_uses=3)
    assert r.status_code == 201
    b = r.json()
    assert b["kind"] == "link" and b["email"] is None and b["max_uses"] == 3 and b["mail_job_id"] is None
    from datetime import datetime, timedelta, timezone
    left = datetime.fromisoformat(b["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)


def test_invalid_requests(person, other):
    assert invite(person, kind="email").status_code == 422
    assert invite(person, kind="email", email="not-an-email").status_code == 422
    assert invite(person, role="wizard").status_code == 422
    assert invite(person, project_id=other.project()["id"]).status_code == 422
    assert invite(person, kind="email", email=person.email).status_code == 409  # already a member


def test_producer_cannot_invite_owner(person):
    producer = join(person, "producer")
    r = invite(producer, "owner")
    assert r.status_code == 403 and r.json()["permission"] == "members.manage_owners"
    assert invite(producer, "director").status_code == 201
    assert invite(person, "owner").status_code == 201  # owners may


def test_artist_cannot_list_or_create_invitations(person):
    artist = join(person, "artist")
    r = artist.client.get("/api/invitations")
    assert r.status_code == 403 and r.json()["permission"] == "members.manage"
    assert invite(artist, "artist").status_code == 403


def test_revoke(person, other):
    i = invite(person).json()
    assert other.client.post(f"/api/invitations/{i['id']}/revoke").status_code == 404  # other workspace
    r = person.client.post(f"/api/invitations/{i['id']}/revoke")
    assert r.status_code == 200 and r.json()["state"] == "revoked" and r.json()["link"] is None
    assert person.client.get("/api/invitations").json() == []
    assert [x["id"] for x in person.client.get("/api/invitations?include_ended=true").json()] == [i["id"]]


def test_revoked_email_invitation_sends_nothing(person):
    i = invite(person, kind="email", email="late@example.com").json()
    person.client.post(f"/api/invitations/{i['id']}/revoke")
    Worker(["llm"]).run(claim_until("llm", uuid.UUID(i["mail_job_id"])))
    assert FAKE_OUTBOX.outbox == []


# --- 2.4 preview and accept (one test per scenario in specs/invitations) ---------------------

def test_preview_needs_no_sign_in(person):
    project = person.project("Harbour")
    i = invite(person, "director", project_id=project["id"]).json()
    anon = Person()
    r = anon.client.get(f"/api/invitations/by-token/{token_of(i['link'])}")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["state"] == "pending" and p["role"] == "director" and p["project_title"] == "Harbour"
    assert p["workspace_name"] == f"{person.name}'s studio" and p["invited_by"] == person.name
    assert anon.client.get("/api/invitations/by-token/nope").status_code == 404
    assert anon.client.post(f"/api/invitations/by-token/{token_of(i['link'])}/accept").status_code in (401, 403)


def test_new_person_signs_up_and_accepts(person):
    project = person.project()
    artist = join(person, "artist")
    active = next(o for o in artist.me["orgs"] if o["active"])
    assert active["id"] == person.org_id and active["role"] == "artist"
    assert len(artist.me["orgs"]) == 2  # their own workspace is kept
    assert [p["id"] for p in artist.client.get("/api/projects").json()] == [project["id"]]


def test_existing_person_accepts_and_can_switch(person, other):
    own = other.org_id
    i = invite(person, "editor").json()
    r = other.client.post(f"/api/invitations/by-token/{token_of(i['link'])}/accept")
    assert r.status_code == 200 and r.json()["joined"] is True and r.json()["role"] == "editor"
    refresh(other)
    assert other.org_id == person.org_id
    assert {o["id"] for o in other.me["orgs"]} == {own, person.org_id}
    assert other.client.post(f"/api/orgs/{own}/activate").status_code == 200
    assert other.client.post(f"/api/orgs/{person.org_id}/activate").status_code == 200


def test_already_member_is_a_no_op(person):
    director = join(person, "director")
    i = invite(person, "artist", max_uses=5).json()
    r = director.client.post(f"/api/invitations/by-token/{token_of(i['link'])}/accept")
    assert r.status_code == 200 and r.json() == {**r.json(), "joined": False, "role": "director"}
    refresh(director)
    roles = [o["role"] for o in director.me["orgs"] if o["id"] == person.org_id]
    assert roles == ["director"]
    assert person.client.get("/api/invitations").json()[0]["uses"] == 0


def test_email_mismatch_is_refused_and_stays_pending(person, other):
    i = invite(person, kind="email", email="ana@example.com").json()
    r = other.client.post(f"/api/invitations/by-token/{token_of(i['link'])}/accept")
    assert r.status_code == 403 and r.json()["error"] == "wrong_email"
    assert person.client.get("/api/invitations").json()[0]["state"] == "pending"
    ana = Person(email="ANA@example.com")
    assert ana.signup().status_code == 201
    assert ana.client.post(f"/api/invitations/by-token/{token_of(i['link'])}/accept").status_code == 200


def test_expired_invitation(person, other):
    i = invite(person).json()
    expire(i["id"], days_ago=1)  # opened 8 days after a 7-day invitation was made
    token = token_of(i["link"])
    assert other.client.get(f"/api/invitations/by-token/{token}").json()["state"] == "expired"
    r = other.client.post(f"/api/invitations/by-token/{token}/accept")
    assert r.status_code == 410 and r.json()["error"] == "expired" and "expired" in r.json()["detail"]
    assert all(o["id"] != person.org_id for o in refresh(other).me["orgs"])


def test_revoked_invitation(person, other):
    i = invite(person).json()
    person.client.post(f"/api/invitations/{i['id']}/revoke")
    token = token_of(i["link"])
    assert other.client.get(f"/api/invitations/by-token/{token}").json()["state"] == "revoked"
    r = other.client.post(f"/api/invitations/by-token/{token}/accept")
    assert r.status_code == 410 and r.json()["error"] == "revoked" and "no longer valid" in r.json()["detail"]


def test_link_used_up(person):
    i = invite(person, "reviewer", max_uses=3).json()
    token = token_of(i["link"])
    for _ in range(3):
        p = Person()
        p.signup()
        assert p.client.post(f"/api/invitations/by-token/{token}/accept").status_code == 200
    fourth = Person()
    fourth.signup()
    assert fourth.client.get(f"/api/invitations/by-token/{token}").json()["state"] == "used_up"
    r = fourth.client.post(f"/api/invitations/by-token/{token}/accept")
    assert r.status_code == 410 and r.json()["error"] == "used_up" and "no longer valid" in r.json()["detail"]
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from invitation_acceptances where invitation_id = :i"),
                          {"i": i["id"]}).scalar() == 3


def test_project_invitation_creates_project_role(person):
    p1, p2 = person.project("One"), person.project("Two")
    client = join(person, "client", project_id=p1["id"])
    assert client.client.get(f"/api/projects/{p1['id']}").status_code == 200
    assert client.client.get(f"/api/projects/{p2['id']}").status_code == 404
    with tenant_session(person.company_id) as db:
        rows = db.execute(text("select project_id::text, role::text from project_members where user_id = :u"),
                          {"u": client.me["user"]["id"]}).all()
    assert rows == [(p1["id"], "client")]


def test_expiry_can_be_given_as_a_time(person):
    from datetime import datetime, timedelta, timezone
    at = datetime.now(timezone.utc) + timedelta(days=3)
    r = invite(person, expires_at=at.isoformat())
    assert r.status_code == 201
    assert abs(datetime.fromisoformat(r.json()["expires_at"]) - at) < timedelta(seconds=5)
    assert invite(person, expires_at=(at + timedelta(days=100)).isoformat()).status_code == 422
    assert invite(person, expires_at=(at - timedelta(days=4)).isoformat()).status_code == 422
