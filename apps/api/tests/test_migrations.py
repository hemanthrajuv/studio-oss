# SPDX-License-Identifier: AGPL-3.0-or-later
from alembic import command
from sqlalchemy import text

from conftest import alembic_config

TABLES = {"users", "sessions", "login_attempts", "companies", "organisations", "memberships",
          "projects", "assets", "jobs", "job_events", "model_calls", "project_members"}
TENANT = TABLES - {"users", "sessions", "login_attempts"}


def tables(engine):
    with engine.connect() as c:
        return {r[0]: r[1] for r in c.execute(text(
            "select tablename, rowsecurity from pg_tables where schemaname = 'public'"))}


def test_downgrade_then_upgrade(database):
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    assert not (tables(database).keys() & TABLES)
    command.upgrade(cfg, "head")
    got = tables(database)
    assert TABLES <= got.keys()
    assert {t for t in TABLES if got[t]} == TENANT  # row-level security on every tenant table


def test_app_role_exists_without_bypass(database):
    with database.connect() as c:
        row = c.execute(text("select rolsuper, rolbypassrls, rolcanlogin from pg_roles "
                             "where rolname = 'studio_app'")).one()
    assert tuple(row) == (False, False, True)
