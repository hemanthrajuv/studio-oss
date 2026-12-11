# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test setup: always the test database and the fake model adapter.

The `database` fixture rebuilds the test schema once per run (downgrade base, upgrade head),
which also proves the migration runs both ways.
"""
import os
import pathlib
import tempfile

os.environ["STUDIO_ENV"] = "test"
os.environ.setdefault("STUDIO_OBJECTS_ROOT", tempfile.mkdtemp(prefix="studio-test-objects-"))
os.environ.setdefault("STUDIO_JOB_BACKOFF_BASE", "0.05")

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from studio.db import DatabaseUnreachable, check_database, owner_engine  # noqa: E402

API_DIR = pathlib.Path(__file__).resolve().parents[1]
SCHEMA_BUILT = "STUDIO_TEST_SCHEMA_BUILT"


def _drops_pooled_connections(migrate):
    """Wrap an alembic command so the app's pools are emptied afterwards. A migration drops and recreates
    tables and types; a pooled connection's prepared statements would keep plans for the old ones, and a
    later test fails ("cached plan must not change result type", "cache lookup failed for type") only
    when it runs after a migrating test (tests/test_pool_after_migrations.py)."""
    def run(*args, **kwargs):
        try:
            return migrate(*args, **kwargs)
        finally:
            from studio import db
            for engine in (db.owner_engine, db.app_engine):
                if engine.cache_info().currsize:
                    engine().dispose()
    return run


command.upgrade = _drops_pooled_connections(command.upgrade)
command.downgrade = _drops_pooled_connections(command.downgrade)


def alembic_config() -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def database():
    """The test database at the latest schema, or the run stops with a clear message."""
    try:
        check_database(owner_engine())
    except DatabaseUnreachable as e:
        pytest.exit(str(e) + "\n(is the SSH tunnel up? see docs/technical.md)", returncode=3)
    cfg = alembic_config()
    if os.environ.get(SCHEMA_BUILT) != "1":
        command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    # A pytest that a test starts (studio.agent.redteam.run) inherits this and reuses the schema: rebuilding
    # it would recreate every table and type under this run and wipe its rows (test_pool_after_migrations.py).
    os.environ[SCHEMA_BUILT] = "1"
    return owner_engine()


# --- API helpers -----------------------------------------------------------------------------

import uuid  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

PASSWORD = "correct horse battery"


class Person:
    """A browser: its own cookie jar, signed up through the API, sending its CSRF token."""

    def __init__(self, email: str | None = None, name: str = "Test Person"):
        from studio.main import app
        self.email = email or f"p-{uuid.uuid4().hex[:12]}@example.com"
        self.name = name
        self.client = TestClient(app)
        self.me: dict = {}

    def signup(self, password: str = PASSWORD):
        r = self.client.post("/api/auth/signup", json={"email": self.email, "name": self.name,
                                                       "password": password})
        if r.status_code == 201:
            self._signed_in(r.json())
        return r

    def signin(self, password: str = PASSWORD, email: str | None = None):
        r = self.client.post("/api/auth/signin", json={"email": email or self.email, "password": password})
        if r.status_code == 200:
            self._signed_in(r.json())
        return r

    def _signed_in(self, me: dict):
        self.me = me
        self.client.headers["X-CSRF-Token"] = me["csrf_token"]

    @property
    def company_id(self) -> str:
        return next(o["company_id"] for o in self.me["orgs"] if o["active"])

    @property
    def org_id(self) -> str:
        return self.me["active_org_id"]

    def project(self, title: str = "A film") -> dict:
        r = self.client.post("/api/projects", json={"title": title})
        assert r.status_code == 201, r.text
        return r.json()


@pytest.fixture
def person(database) -> Person:
    p = Person()
    assert p.signup().status_code == 201
    return p


@pytest.fixture
def other(database) -> Person:
    p = Person(name="Someone Else")
    assert p.signup().status_code == 201
    return p
