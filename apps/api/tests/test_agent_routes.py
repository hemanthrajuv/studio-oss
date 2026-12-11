# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 6.4: /agents, /agents/switches/{agent}, /agents/limits, /agents/settings, /agents/calls(.csv)."""
import csv
import io
import uuid

import pytest

from peoplehelpers import new_member, uid
from studio.agent import audit, guard


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(guard.ENV, raising=False)
    monkeypatch.delenv("STUDIO_RESEARCH_DOMAINS", raising=False)
    guard.invalidate()
    yield
    guard.invalidate()


def test_overview_lists_policies_switches_and_limits(person, monkeypatch):
    monkeypatch.setenv(guard.ENV, "mcp")
    r = person.client.get("/api/agents")
    assert r.status_code == 200, r.text
    body = r.json()
    names = {p["name"]: p for p in body["policies"]}
    assert names["copilot"]["writes"] == "propose" and names["references.research"]["model_web_tools"] == "search+fetch"
    assert names["mcp"]["paused_by"] == "instance" and names["copilot"]["paused_by"] is None
    assert [s["agent"] for s in body["switches"]] == ["*", "copilot", "mcp", "research", "writing", "judges", "workflows"]
    assert body["instance_paused"] == ["mcp"]
    assert body["limits"]["defaults"]["token"] == {"calls_per_minute": 60, "spend_usd_per_day": "25"}
    person.client.put("/api/agents/switches/writing", json={"paused": True, "note": "deadline"})
    sw = {s["agent"]: s for s in person.client.get("/api/agents").json()["switches"]}
    assert sw["writing"]["paused"] and sw["writing"]["note"] == "deadline" and sw["writing"]["by"] == uid(person)
    assert {p["name"]: p for p in person.client.get("/api/agents").json()["policies"]}["critique"]["paused_by"] == "workspace"


def test_switch_unknown_agent_is_404_and_resume_works(person):
    assert person.client.put("/api/agents/switches/skynet", json={"paused": True}).status_code == 404
    assert person.client.put("/api/agents/switches/critique", json={"paused": True}).json()["paused"] is True
    assert guard.paused_by(person.company_id, "critique") == "workspace"
    r = person.client.put("/api/agents/switches/critique", json={"paused": False})
    assert r.json()["paused"] is False and guard.paused_by(person.company_id, "critique") is None
    log = person.client.get("/api/agents/calls", params={"agent": "critique"}).json()
    assert [(c["tool"], c["decision"]) for c in log] == [("agents.switch", "confirmed"), ("agents.switch", "paused")]


def test_limits_put_get_and_reset(person):
    token = str(uuid.uuid4())
    r = person.client.put("/api/agents/limits", json={"scope": "token", "ref": token, "calls_per_minute": 10,
                                                      "spend_usd_per_day": 5})
    assert r.status_code == 200, r.text
    [row] = r.json()["rows"]
    assert (row["scope"], row["ref"], row["calls_per_minute"], row["spend_usd_per_day"]) == ("token", token, 10, "5.0000")
    r = person.client.put("/api/agents/limits", json={"scope": "agent", "ref": "critique", "calls_per_minute": 50})
    assert len(r.json()["rows"]) == 2
    assert person.client.get("/api/agents/limits").json()["rows"][0]["ref"] == "critique"
    r = person.client.put("/api/agents/limits", json={"scope": "token", "ref": token})  # both empty: defaults
    assert [x["ref"] for x in r.json()["rows"]] == ["critique"]
    assert person.client.put("/api/agents/limits", json={"scope": "agent", "ref": "ghost", "calls_per_minute": 1}
                             ).status_code == 422
    assert person.client.put("/api/agents/limits", json={"scope": "token", "ref": "not-an-id", "calls_per_minute": 1}
                             ).status_code == 422
    assert person.client.put("/api/agents/limits", json={"scope": "agent", "ref": "critique", "calls_per_minute": -1}
                             ).status_code == 422


def test_research_domains(person, monkeypatch):
    monkeypatch.setenv("STUDIO_RESEARCH_DOMAINS", "commons.wikimedia.org, loc.gov")
    assert person.client.get("/api/agents/settings").json() == {
        "research_domains": [], "instance_domains": ["commons.wikimedia.org", "loc.gov"]}
    r = person.client.put("/api/agents/settings", json={"research_domains": ["https://Museum.example.org/",
                                                                             "archive.org", "archive.org"]})
    assert r.status_code == 200 and r.json()["research_domains"] == ["museum.example.org", "archive.org"]
    assert person.client.get("/api/agents/settings").json()["research_domains"] == ["museum.example.org", "archive.org"]
    assert person.client.put("/api/agents/settings", json={"research_domains": ["not a domain"]}).status_code == 422
    assert person.client.put("/api/agents/settings", json={"research_domains": ["localhost"]}).status_code == 422


def _seed_log(person, token):
    me = uid(person)
    audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="ran", tool="projects.list",
                 token_id=token, user_id=me)
    audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="rate_limited", tool="projects.list",
                 token_id=token, user_id=me, reason="=cmd|' /C calc'!A0")
    audit.record(company_id=person.company_id, agent="copilot", via="copilot", decision="proposed", tool="tasks.move",
                 user_id=me)
    audit.record(company_id=person.company_id, agent="critique", via="job", decision="secret_refused",
                 tool="=HYPERLINK(\"http://evil\")")  # a tool name taken from a model's request


def test_calls_filters_and_csv(person, other):
    token = uuid.uuid4()
    _seed_log(person, token)
    _seed_log(other, uuid.uuid4())
    get = lambda **q: person.client.get("/api/agents/calls", params=q)  # noqa: E731
    assert len(get().json()) == 4
    assert [c["decision"] for c in get(token=str(token)).json()] == ["rate_limited", "ran"]
    assert [c["agent"] for c in get(agent="copilot").json()] == ["copilot"]
    assert [c["agent"] for c in get(decision="secret_refused").json()] == ["critique"]
    assert len(get(user=uid(person)).json()) == 3
    assert get(decision="nonsense").status_code == 422
    newest = get().json()[0]["at"]
    assert len(get(**{"from": newest}).json()) == 1 and len(get(to=newest).json()) == 3
    assert len(get(limit=2).json()) == 2
    r = person.client.get("/api/agents/calls.csv", params={"token": str(token)})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [x["decision"] for x in rows] == ["rate_limited", "ran"]
    assert rows[0]["reason"].startswith("'=")  # no spreadsheet formulas
    rows = list(csv.DictReader(io.StringIO(person.client.get("/api/agents/calls.csv",
                                                            params={"agent": "critique"}).text)))
    assert rows[0]["tool"].startswith("'=")


def test_other_tenant_sees_nothing(person, other):
    _seed_log(person, uuid.uuid4())
    person.client.put("/api/agents/limits", json={"scope": "agent", "ref": "critique", "calls_per_minute": 5})
    person.client.put("/api/agents/switches/*", json={"paused": True})
    person.client.put("/api/agents/settings", json={"research_domains": ["archive.org"]})
    assert other.client.get("/api/agents/calls").json() == []
    assert other.client.get("/api/agents/limits").json()["rows"] == []
    assert other.client.get("/api/agents/settings").json()["research_domains"] == []
    assert not any(s["paused"] for s in other.client.get("/api/agents").json()["switches"])
    assert guard.paused_by(other.company_id, "copilot") is None


def test_permissions_per_endpoint(person):
    producer = new_member(person, "producer", "Producer")
    artist = new_member(person, "artist", "Artist")
    views = [("get", "/api/agents"), ("get", "/api/agents/calls"), ("get", "/api/agents/calls.csv")]
    manages = [("put", "/api/agents/switches/copilot", {"paused": True}), ("get", "/api/agents/limits", None),
               ("put", "/api/agents/limits", {"scope": "agent", "ref": "critique", "calls_per_minute": 3}),
               ("get", "/api/agents/settings", None), ("put", "/api/agents/settings", {"research_domains": []})]
    for method, path in views:
        assert getattr(producer.client, method)(path).status_code == 200, path
        r = getattr(artist.client, method)(path)
        assert r.status_code == 403 and r.json()["permission"] == "agents.audit.view", path
    for method, path, body in manages:
        kw = {"json": body} if body is not None else {}
        for who in (producer, artist):
            r = getattr(who.client, method)(path, **kw)
            assert r.status_code == 403 and r.json()["permission"] == "agents.manage", path
        assert getattr(person.client, method)(path, **kw).status_code == 200, path


def test_status_is_readable_by_every_member_but_not_client_guests(person, monkeypatch):
    director, reviewer = new_member(person, "director", "Director"), new_member(person, "reviewer", "Reviewer")
    client = new_member(person, "client", "Client")
    assert director.client.get("/api/agents").status_code == 403  # the full overview stays audit-only
    assert director.client.get("/api/agents/status").json() == {"paused": False, "groups": [], "by": None}
    person.client.put("/api/agents/switches/copilot", json={"paused": True, "note": "private note"})
    body = reviewer.client.get("/api/agents/status").json()
    assert body == {"paused": True, "groups": ["copilot"], "by": "workspace"}
    assert "private note" not in str(body)
    r = client.client.get("/api/agents/status")
    assert r.status_code == 403, r.text
    monkeypatch.setenv(guard.ENV, "1")
    guard.invalidate()
    assert director.client.get("/api/agents/status").json() == {"paused": True, "groups": ["*", "copilot"],
                                                                 "by": "instance"}
