# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 1.2: agent_calls (append-only), agent_limits, agent_switches, agent_settings with RLS."""
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import alembic_config
from studio.agent.models import AGENT_TENANT_MODELS
from studio.db import app_engine, owner_engine, tenant_session

TENANT = {"agent_calls", "agent_limits", "agent_switches", "agent_settings"}


def seed(company_id: str) -> dict:
    """One row in every agent table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        call = q("insert into agent_calls (company_id, agent, via, tool, decision) "
                 "values (:c, 'copilot', 'copilot', 'projects.list', 'ran') returning id")
        q("insert into agent_limits (company_id, scope, ref, calls_per_minute) values (:c, 'agent', 'critique', 10)")
        q("insert into agent_switches (company_id, agent, paused) values (:c, '*', false)")
        q("insert into agent_settings (company_id, research_domains) values (:c, '{wikimedia.org}')")
    return {"call": call}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_models_cover_the_tenant_tables():
    assert {m.__tablename__ for m in AGENT_TENANT_MODELS} == TENANT


def test_every_agent_table_is_isolated(two):
    a, b, _, _ = two
    with tenant_session(a) as db:
        for t in sorted(TENANT):
            assert set(db.execute(text(f"select distinct company_id::text from {t}")).scalars()) == {a}, t
    with app_engine().connect() as c:
        for t in sorted(TENANT):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t


def test_cross_tenant_insert_rejected(two):
    a, b, _, _ = two
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into agent_calls (company_id, agent, via, decision) "
                            "values (:b, 'x', 'job', 'ran')"), {"b": b})


def test_app_role_can_insert_and_read_audit_rows(two):
    a, _, _, _ = two
    with tenant_session(a) as db:
        db.execute(text("insert into agent_calls (company_id, agent, via, decision, reason) "
                        "values (:a, 'mcp', 'mcp', 'rate_limited', 'over 60/min')"), {"a": a})
    with tenant_session(a) as db:
        assert db.execute(text("select count(*) from agent_calls")).scalar() == 2


def test_audit_rows_cannot_be_updated_or_deleted(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update agent_calls set decision = 'confirmed' where id = :i"), {"i": rows_a["call"]})
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from agent_calls where id = :i"), {"i": rows_a["call"]})
    with tenant_session(a) as db:
        assert db.execute(text("select decision from agent_calls where id = :i"),
                          {"i": rows_a["call"]}).scalar() == "ran"


def test_decision_and_scope_are_checked(two):
    a, _, _, _ = two
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("insert into agent_calls (company_id, agent, via, decision) "
                            "values (:a, 'x', 'job', 'whatever')"), {"a": a})
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("insert into agent_limits (company_id, scope, ref) values (:a, 'planet', 'x')"),
                       {"a": a})


def test_migration_runs_down_and_up(database):
    cfg = alembic_config()
    command.downgrade(cfg, "0007_1")
    with owner_engine().connect() as c:
        assert c.execute(text("select to_regclass('agent_calls')")).scalar() is None
    command.upgrade(cfg, "head")
    with owner_engine().connect() as c:
        assert c.execute(text("select to_regclass('agent_calls')")).scalar() == "agent_calls"
