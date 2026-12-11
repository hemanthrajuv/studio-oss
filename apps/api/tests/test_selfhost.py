# SPDX-License-Identifier: AGPL-3.0-or-later
"""Self-hosting guards (open-source-release 6.1): required settings, the schema guard, liveness vs readiness."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from studio.ops import schema, settings_check

PROD_ENV = {
    "STUDIO_ENV": "prod",
    "STUDIO_DATABASE_URL": "postgresql+psycopg://studio:pw@127.0.0.1:1/studio",
    "STUDIO_APP_DB_PASSWORD": "pw",
    "STUDIO_APP_ORIGIN": "https://studio.example.org",
    "STUDIO_SECRET_KEY": "x" * 64,
}


def _start(env: dict) -> subprocess.CompletedProcess:
    full = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    full.update(env)
    return subprocess.run([sys.executable, "-c", "import studio.main"], env=full, capture_output=True, text=True,
                          timeout=120)


def test_missing_secret_key_refuses_start_naming_it():
    r = _start({**PROD_ENV, "STUDIO_SECRET_KEY": "", "STUDIO_APP_ORIGIN": ""})
    assert r.returncode != 0
    assert "required setting(s) missing" in r.stderr
    assert "STUDIO_SECRET_KEY" in r.stderr and "STUDIO_APP_ORIGIN" in r.stderr  # every missing one, not the first
    assert "STUDIO_DATABASE_URL:" not in r.stderr


def test_blank_secret_key_never_falls_back_in_production():
    r = _start({**PROD_ENV, "STUDIO_SECRET_KEY": "   "})
    assert r.returncode != 0 and "STUDIO_SECRET_KEY" in r.stderr


def test_required_settings_follow_the_manifest():
    env = {"STUDIO_SECRET_KEY": "k", "STUDIO_DATABASE_URL": "u", "STUDIO_APP_DATABASE_URL": "a",
           "STUDIO_APP_ORIGIN": "o"}
    assert settings_check.missing(env) == []  # the app URL stands in for the app password
    s3 = {**env, "STUDIO_OBJECTS_BACKEND": "s3"}
    assert [r.name for r in settings_check.missing(s3)] == ["STUDIO_OBJECTS_BUCKET"]


def test_database_down_means_not_ready_but_alive(person, monkeypatch):
    import studio.db as db

    def down(engine=None):
        raise db.DatabaseUnreachable("database unreachable at postgresql+psycopg://studio_app@db:5432/studio")

    monkeypatch.setattr(db, "check_database", down)
    ready = person.client.get("/api/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["status"] == "not ready" and body["checks"]["database"].startswith("unreachable")
    health = person.client.get("/api/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"


def test_ready_when_everything_is_usable(person):
    r = person.client.get("/api/ready")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ready", "checks": {"database": "ok", "objects": "ok", "schema": "ok"}}


def test_schema_behind_refuses_start_and_is_not_ready(person, monkeypatch):
    monkeypatch.setattr(schema, "current", lambda: ("0001_1",))
    with pytest.raises(schema.SchemaBehind, match="this release needs .*run the migrations"):
        schema.guard()
    r = person.client.get("/api/ready")
    assert r.status_code == 503 and "0001_1" in r.json()["checks"]["schema"]

    from studio.config import get_settings
    from studio.main import create_app
    monkeypatch.setattr(get_settings(), "env", "prod")
    with pytest.raises(schema.SchemaBehind):
        create_app()


def test_schema_guard_lets_an_unreachable_database_start(monkeypatch):
    import studio.db as db

    def down(engine=None):
        raise db.DatabaseUnreachable("database unreachable")

    monkeypatch.setattr(db, "check_database", down)
    schema.guard()  # no exception: readiness reports it instead
