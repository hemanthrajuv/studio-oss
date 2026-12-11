# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 1.3: agents.manage and agents.audit.view, per role, and enforced on /agents."""
from peoplehelpers import new_member
from studio.agent import perms
from studio.people.permissions import PERMISSIONS, Role

# design.md "Endpoints (under /api) and permissions", column order O P D A E R C
TABLE = """
agents.manage      1000000
agents.audit.view  1100000
"""


def test_agent_permissions_per_role():
    for line in TABLE.strip().splitlines():
        name, bits = line.split()
        assert PERMISSIONS[name] == frozenset(r for r, b in zip(Role, bits) if b == "1"), name
    assert perms.AGENTS_MANAGE == "agents.manage" and perms.AGENTS_AUDIT_VIEW == "agents.audit.view"


def test_director_cannot_pause_agents(person):
    director = new_member(person, "director", "Director")
    r = director.client.put("/api/agents/switches/copilot", json={"paused": True})
    assert r.status_code == 403, r.text
    assert r.json()["permission"] == "agents.manage"
    assert director.client.get("/api/agents").status_code == 403
    r = person.client.put("/api/agents/switches/copilot", json={"paused": True, "note": "testing"})
    assert r.status_code == 200 and r.json()["paused"] is True


def test_producer_sees_the_audit_log_but_cannot_manage(person):
    producer = new_member(person, "producer", "Producer")
    assert producer.client.get("/api/agents").status_code == 200
    assert producer.client.get("/api/agents/calls").status_code == 200
    for method, path, body in (("put", "/api/agents/switches/*", {"paused": True}),
                               ("get", "/api/agents/limits", None), ("get", "/api/agents/settings", None),
                               ("put", "/api/agents/settings", {"research_domains": []})):
        r = getattr(producer.client, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 403 and r.json()["permission"] == "agents.manage", (path, r.text)
