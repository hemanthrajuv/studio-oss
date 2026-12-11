# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings, read from the environment and the repo-root `.env`.

Two database roles are used:
  owner (`studio`)   runs migrations and the job claim; its URL is STUDIO_DATABASE_URL.
  app (`studio_app`) everything else; row-level security applies to it. Its URL is
                     STUDIO_APP_DATABASE_URL, or the owner URL with the user swapped for
                     `studio_app` and the password STUDIO_APP_DB_PASSWORD.
With STUDIO_ENV=test the test database (STUDIO_TEST_DATABASE_URL) is used instead, and the
model gateway is forced to the fake adapter.
"""
from __future__ import annotations

import functools
import pathlib
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
APP_ROLE = "studio_app"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STUDIO_", env_file=REPO_ROOT / ".env", extra="ignore", case_sensitive=False
    )

    env: Literal["dev", "test", "prod"] = "dev"

    database_url: str = "postgresql+psycopg://studio@127.0.0.1:55440/studio"
    test_database_url: str | None = None
    app_database_url: str | None = None
    app_db_password: str | None = None

    secret_key: str = ""
    app_origin: str = "http://localhost:3000"
    cookie_secure: bool | None = None  # None: secure when app_origin is https
    session_days: int = 30

    objects_backend: str = "local"
    objects_root: str = "data/objects"
    objects_bucket: str = "studio"
    objects_prefix: str = ""
    objects_endpoint: str | None = None
    objects_region: str | None = None
    max_upload_bytes: int = 512 * 1024 * 1024
    media_url_seconds: int = 3600

    job_lease_seconds: int = 30
    job_backoff_base: float = 5.0
    job_poll_seconds: float = 0.5

    llm_adapter: Literal["auto", "fake", "claude_cli", "anthropic"] = "auto"
    anthropic_api_key: str | None = None  # also read without the prefix, see below

    mail_backend: Literal["console", "smtp", "fake"] = "console"  # forced to fake when env=test
    smtp_url: str | None = None  # smtp://user:pass@host:587?starttls=1, or smtps://...:465
    mail_from: str = "Studio <studio@localhost>"

    @property
    def is_test(self) -> bool:
        return self.env == "test"

    @property
    def owner_url(self) -> str:
        if self.is_test:
            if not self.test_database_url:
                raise RuntimeError("STUDIO_TEST_DATABASE_URL is not set; tests never use the dev database")
            return self.test_database_url
        return self.database_url

    @property
    def app_url(self) -> str:
        if self.app_database_url and not self.is_test:
            return self.app_database_url
        if not self.app_db_password:
            raise RuntimeError("STUDIO_APP_DB_PASSWORD is not set (password of the studio_app role)")
        url = make_url(self.owner_url).set(username=APP_ROLE, password=self.app_db_password)
        return url.render_as_string(hide_password=False)

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_origin.startswith("https://")

    @property
    def objects_config(self) -> dict:
        return {
            "backend": self.objects_backend,
            "root": self.objects_root,
            "bucket": self.objects_bucket,
            "prefix": self.objects_prefix,
            "endpoint_url": self.objects_endpoint,
            "region": self.objects_region,
        }


class _Anthropic(BaseSettings):
    """ANTHROPIC_API_KEY is the conventional name; accept it without the STUDIO_ prefix."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")
    anthropic_api_key: str | None = None


@functools.lru_cache
def get_settings() -> Settings:
    s = Settings()
    if not s.anthropic_api_key:
        s.anthropic_api_key = _Anthropic().anthropic_api_key
    if s.env == "prod":
        from studio.ops import settings_check
        settings_check.check(REPO_ROOT / ".env")  # names every missing required setting (studio/upgrade.yaml)
        # and the values Settings actually parsed: production never runs on a default secret
        if not s.secret_key.strip():
            raise settings_check.MissingSettings([r for r in settings_check.requirements()
                                                  if r.name == "STUDIO_SECRET_KEY"])
    elif not s.secret_key:
        s.secret_key = "dev-only-insecure-secret-key"
    return s
