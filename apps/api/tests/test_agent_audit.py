# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 6.1: audit.record() writes one redacted row per decision kind, with a trace link."""
import uuid

import pytest
from sqlalchemy import text

from studio.agent import audit
from studio.db import tenant_session

TOKEN = "stu_" + "k3Y9" * 6


def test_each_decision_kind_writes_one_redacted_row(person):
    trace = uuid.uuid4()
    user = person.me["user"]["id"]
    ids = {}
    for decision in audit.DECISIONS:
        ids[decision] = audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision=decision,
                                     tool="projects.update", args={"title": f"x {TOKEN}", "password": "hunter2xx"},
                                     reason=f"because {TOKEN}", user_id=user, trace_id=trace, status_code=200)
    with tenant_session(person.company_id) as db:
        rows = db.execute(text("select id, decision, args, reason, trace_id, user_id from agent_calls")).mappings().all()
    assert sorted(r["decision"] for r in rows) == sorted(audit.DECISIONS)
    for r in rows:
        assert r["id"] == ids[r["decision"]]
        assert r["args"] == {"title": "x [REDACTED:studio_token]", "password": "[REDACTED:by_name]"}
        assert r["reason"] == "because [REDACTED:studio_token]"
        assert r["trace_id"] == trace and str(r["user_id"]) == user


def test_unknown_decision_or_via_is_a_programming_error(person):
    with pytest.raises(ValueError):
        audit.record(company_id=person.company_id, agent="mcp", via="mcp", decision="shrugged")
    with pytest.raises(ValueError):
        audit.record(company_id=person.company_id, agent="mcp", via="carrier-pigeon", decision="ran")


def test_record_survives_the_callers_rollback(person):
    try:
        with tenant_session(person.company_id) as db:
            db.execute(text("select 1"))
            audit.record(company_id=person.company_id, agent="copilot", via="copilot", decision="refused_permission")
            raise RuntimeError("caller fails")
    except RuntimeError:
        pass
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from agent_calls where decision = 'refused_permission'")).scalar() == 1
