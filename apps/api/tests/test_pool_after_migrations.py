# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that migrate the schema mid-run (downgrade, then upgrade) recreate tables and types under live
pools. A pooled connection keeps its prepared statements, whose plans then point at the old objects:
later tests failed with "cached plan must not change result type" or "cache lookup failed for type"
only when they ran after such a test. conftest drops pooled connections after every migration command."""
from alembic import command
from sqlalchemy import text

from conftest import API_DIR, alembic_config
from studio.db import app_engine, owner_engine


def backend(engine) -> int:
    with engine.connect() as c:
        return c.execute(text("select pg_backend_pid()")).scalar_one()


def test_a_migration_command_leaves_no_pooled_connection_behind(database):
    before = {e: backend(e) for e in (app_engine(), owner_engine())}
    command.upgrade(alembic_config(), "head")  # already at head: changes nothing, still runs the command
    for engine, pid in before.items():
        assert backend(engine) != pid, engine.url.username


def test_a_pytest_started_by_a_test_reuses_the_schema_instead_of_rebuilding_it(database):
    """redteam.run starts a nested pytest on the same database; its `database` fixture used to downgrade to
    base and upgrade again under this run, recreating every table and type (and wiping this run's rows)."""
    import subprocess
    import sys

    def role_type() -> int:
        with owner_engine().connect() as c:
            return c.execute(text("select oid from pg_type where typname = 'role'")).scalar_one()
    before = role_type()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_pool_after_migrations.py::test_a_migration_command_leaves_no_pooled_connection_behind"],
                       capture_output=True, text=True, cwd=API_DIR)
    assert r.returncode == 0, r.stdout[-2000:]
    assert role_type() == before
