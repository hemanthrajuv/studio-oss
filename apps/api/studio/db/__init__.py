# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database access: engines for the owner and app roles, sessions, and the tenant context.

The API and the job handlers use the app role (`studio_app`), on which row-level security applies.
Every tenant query runs inside a transaction that first calls `set_company(db, company_id)`.
"""
from __future__ import annotations

import contextlib
import functools
import uuid
from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from studio.config import get_settings


class DatabaseUnreachable(RuntimeError):
    pass


def _engine(url: str) -> Engine:
    engine = create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20,
                           connect_args={"connect_timeout": 5})
    from studio import telemetry
    telemetry.instrument_engine(engine)  # SQLAlchemy spans (exported only when OTLP is configured)
    return engine


@functools.lru_cache
def owner_engine() -> Engine:
    return _engine(get_settings().owner_url)


@functools.lru_cache
def app_engine() -> Engine:
    return _engine(get_settings().app_url)


@functools.lru_cache
def _app_sessions() -> sessionmaker[Session]:
    return sessionmaker(app_engine(), expire_on_commit=False)


@functools.lru_cache
def _owner_sessions() -> sessionmaker[Session]:
    return sessionmaker(owner_engine(), expire_on_commit=False)


def app_session() -> Session:
    return _app_sessions()()


def owner_session() -> Session:
    return _owner_sessions()()


def reset_engines() -> None:
    """Forget cached engines (tests change settings between runs)."""
    for f in (owner_engine, app_engine, _app_sessions, _owner_sessions):
        f.cache_clear()


def check_database(engine: Engine | None = None) -> None:
    """Raise DatabaseUnreachable with a clear message when the database cannot be reached."""
    engine = engine or owner_engine()
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
    except OperationalError as e:
        host = engine.url.render_as_string(hide_password=True)
        raise DatabaseUnreachable(f"database unreachable at {host}: {e.orig}") from e


def set_company(db: Session, company_id: uuid.UUID | str | None) -> None:
    """Act for one company for the rest of the current transaction (SET LOCAL app.company_id)."""
    db.execute(text("select set_config('app.company_id', :c, true)"),
               {"c": str(company_id) if company_id else ""})


@contextlib.contextmanager
def tenant_session(company_id: uuid.UUID | str) -> Iterator[Session]:
    """A transaction as the app role acting for one company; commits on success."""
    with app_session() as db, db.begin():
        set_company(db, company_id)
        yield db
