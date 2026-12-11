# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 1.1: api_tokens, copilot_threads, copilot_messages, copilot_actions with RLS, and the
api_token_lookup(hash) SECURITY DEFINER function (only live tokens, before any company is known)."""
import hashlib
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import alembic_config
from studio.copilot.models import COPILOT_TENANT_MODELS
from studio.db import app_engine, owner_engine, tenant_session
from studio.tokens.models import ApiToken

TENANT = {"api_tokens", "copilot_threads", "copilot_messages", "copilot_actions"}


def h(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def seed(company_id: str, tag: str) -> dict:
    """One row in every new table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        user = q("select user_id from memberships where company_id = :c limit 1")
        token = q("insert into api_tokens (company_id, user_id, name, prefix, token_hash, scopes) "
                  "values (:c, :u, 'laptop', 'stu_abcd', :h, '{read}') returning id", u=user, h=h(f"live-{tag}"))
        q("insert into api_tokens (company_id, user_id, name, prefix, token_hash, scopes, revoked_at) "
          "values (:c, :u, 'old', 'stu_efgh', :h, '{read}', now())", u=user, h=h(f"revoked-{tag}"))
        q("insert into api_tokens (company_id, user_id, name, prefix, token_hash, scopes, expires_at) "
          "values (:c, :u, 'gone', 'stu_ijkl', :h, '{read}', now() - interval '1 minute')", u=user,
          h=h(f"expired-{tag}"))
        thread = q("insert into copilot_threads (company_id, user_id) values (:c, :u) returning id", u=user)
        msg = q("insert into copilot_messages (company_id, thread_id, role, text) "
                "values (:c, :t, 'user', 'what next?') returning id", t=thread)
        q("insert into copilot_actions (company_id, thread_id, message_id, user_id, tool, summary, kind) "
          "values (:c, :t, :m, :u, 'move_task', 'Move a task', 'write')", t=thread, m=msg, u=user)
    return {"token": token, "user": user}


@pytest.fixture
def two(database, person, other):
    run = uuid.uuid4().hex[:8]
    a, b = seed(person.company_id, "a" + run), seed(other.company_id, "b" + run)
    a["run"] = b["run"] = run
    return person.company_id, other.company_id, a, b


def test_models_cover_the_tenant_tables():
    assert {m.__tablename__ for m in COPILOT_TENANT_MODELS} | {ApiToken.__tablename__} == TENANT


def test_every_new_table_is_isolated(two):
    a, b, _, _ = two
    with tenant_session(a) as db:
        for t in sorted(TENANT):
            assert set(db.execute(text(f"select distinct company_id::text from {t}")).scalars()) == {a}, t
    with app_engine().connect() as c:  # no company set: nothing
        for t in sorted(TENANT):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t


def test_cross_tenant_insert_rejected(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into copilot_threads (company_id, user_id) values (:b, :u)"),
                       {"b": b, "u": rows_b["user"]})


def test_lookup_finds_live_tokens_of_any_company_and_nothing_else(two):
    a, b, rows_a, rows_b = two
    with app_engine().connect() as c:  # the app role, no company set
        def find(value):
            return c.execute(text("select id, company_id from api_token_lookup(:h)"), {"h": h(value)}).all()
        run = rows_a["run"]
        assert [(r.id, str(r.company_id)) for r in find("live-a" + run)] == [(rows_a["token"], a)]
        assert [(r.id, str(r.company_id)) for r in find("live-b" + run)] == [(rows_b["token"], b)]
        for dead in ("revoked-a" + run, "expired-b" + run, "never-issued"):
            assert find(dead) == [], dead


def test_app_role_cannot_delete_tokens(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from api_tokens where id = :i"), {"i": rows_a["token"]})


def test_scopes_and_statuses_are_checked(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("update api_tokens set scopes = '{admin}' where id = :i"), {"i": rows_a["token"]})
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("update copilot_actions set status = 'maybe'"))


def test_downgrade_one_step_and_back(database):
    cfg = alembic_config()
    command.downgrade(cfg, "0014_1")
    with owner_engine().connect() as c:
        left = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
        assert not (left & TENANT)
        assert c.execute(text("select count(*) from pg_proc where proname = 'api_token_lookup'")).scalar() == 0
        assert "agent_calls" in left  # agent-security's table is not ours to drop
    command.upgrade(cfg, "head")
