# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tenant isolation is enforced by the database: row-level security on every tenant table."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, set_company, tenant_session
from studio.db.models import TENANT_MODELS


def seed_rows(owner, company_id: str) -> dict:
    """One row in every tenant table for a company, written as the owner (bypasses RLS)."""
    with owner.begin() as c:
        org = c.execute(text("select id from organisations where company_id = :c"), {"c": company_id}).scalar()
        project = c.execute(text(
            "insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id"),
            {"c": company_id, "o": org}).scalar()
        c.execute(text("insert into assets (company_id, project_id, key, filename, content_type, size, sha256) "
                       "values (:c, :p, 'k', 'f.png', 'image/png', 1, 'x')"), {"c": company_id, "p": project})
        job = c.execute(text("insert into jobs (company_id, project_id, kind, pool) "
                             "values (:c, :p, 'demo.echo', 'llm') returning id"),
                        {"c": company_id, "p": project}).scalar()
        c.execute(text("insert into job_events (company_id, job_id, kind) values (:c, :j, 'progress')"),
                  {"c": company_id, "j": job})
        c.execute(text("insert into model_calls (company_id, feature, model, source, ok) "
                       "values (:c, 'f', 'm', 'fake', true)"), {"c": company_id})
        c.execute(text("insert into project_members (company_id, project_id, user_id, role) "
                       "select :c, :p, user_id, 'producer' from memberships where company_id = :c limit 1"),
                  {"c": company_id, "p": project})
    return {"org": org, "project": project, "job": job}


@pytest.fixture
def two_tenants(database, person, other):
    a, b = person.company_id, other.company_id
    return a, b, seed_rows(database, a), seed_rows(database, b)


def test_company_sees_none_of_another_in_every_tenant_table(two_tenants):
    a, b, _, _ = two_tenants
    with tenant_session(a) as db:
        for model in TENANT_MODELS:
            table = model.__tablename__
            companies = set(db.execute(text(f"select distinct company_id::text from {table}")).scalars())
            assert companies == {a}, table  # unfiltered query: only A's rows come back
            assert db.execute(text(f"select count(*) from {table} where company_id = :b"),
                              {"b": b}).scalar() == 0, table
        assert db.execute(text("select count(*) from companies where id = :b"), {"b": b}).scalar() == 0
        assert db.execute(text("select count(*) from companies")).scalar() == 1


def test_no_company_set_sees_nothing(two_tenants):
    with app_engine().connect() as c:
        for model in TENANT_MODELS:
            assert c.execute(text(f"select count(*) from {model.__tablename__}")).scalar() == 0


def test_cross_tenant_insert_is_rejected(two_tenants):
    a, b, _, rows_b = two_tenants
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into projects (company_id, org_id, title) values (:b, :o, 'stolen')"),
                       {"b": b, "o": rows_b["org"]})


def test_cross_tenant_update_and_delete_touch_nothing(two_tenants):
    a, _, _, rows_b = two_tenants
    with tenant_session(a) as db:
        assert db.execute(text("update projects set title = 'x' where id = :p"),
                          {"p": rows_b["project"]}).rowcount == 0
        assert db.execute(text("delete from jobs where id = :j"), {"j": rows_b["job"]}).rowcount == 0


def test_moving_own_row_to_another_tenant_is_rejected(two_tenants):
    a, b, rows_a, _ = two_tenants
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("update model_calls set company_id = :b where company_id = :a"), {"a": a, "b": b})


def test_setting_is_local_to_the_transaction(two_tenants):
    a, _, _, _ = two_tenants
    with app_engine().connect() as c:
        with c.begin():
            c.execute(text("select set_config('app.company_id', :a, true)"), {"a": a})
            assert c.execute(text("select count(*) from projects")).scalar() >= 1
        assert c.execute(text("select count(*) from projects")).scalar() == 0


def test_app_role_cannot_bypass_rls(database):
    with app_engine().connect() as c:
        row = c.execute(text("select current_user, rolsuper, rolbypassrls from pg_roles "
                             "where rolname = current_user")).one()
        owned = c.execute(text("select count(*) from pg_tables where schemaname = 'public' "
                               "and tableowner = current_user")).scalar()
    assert tuple(row) == ("studio_app", False, False)
    assert owned == 0  # table owners skip RLS; the app role owns nothing


def test_set_company_helper(two_tenants):
    a, b, _, _ = two_tenants
    from studio.db import app_session
    with app_session() as db, db.begin():
        set_company(db, b)
        assert set(db.execute(text("select company_id::text from projects")).scalars()) == {b}
        set_company(db, str(uuid.uuid4()))
        assert db.execute(text("select count(*) from projects")).scalar() == 0
