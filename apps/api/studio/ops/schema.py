# SPDX-License-Identifier: AGPL-3.0-or-later
"""The schema guard: the code's Alembic head against the database's current revision.

The API refuses to start when the database is behind (run the migrations first: the `migrate` service in
Compose, the pre-upgrade Job in Helm). A database that cannot be reached at start-up is not fatal: the API
starts and reports not ready until it can check."""
from __future__ import annotations

import functools
import pathlib

from sqlalchemy import text

ALEMBIC_INI = pathlib.Path(__file__).resolve().parents[2] / "alembic.ini"


class SchemaBehind(RuntimeError):
    pass


@functools.lru_cache
def heads() -> tuple[str, ...]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    cfg = Config(str(ALEMBIC_INI))
    return tuple(sorted(ScriptDirectory.from_config(cfg).get_heads()))


def current() -> tuple[str, ...]:
    from studio.db import owner_engine
    with owner_engine().connect() as c:
        try:
            rows = c.execute(text("select version_num from alembic_version")).all()
        except Exception:  # noqa: BLE001 - no table yet: an empty database
            return ()
    return tuple(sorted(r[0] for r in rows))


def status() -> tuple[bool, str]:
    """(at head, words for people)."""
    cur, want = current(), heads()
    if cur == want:
        return True, f"at head ({', '.join(want)})"
    return False, (f"database schema is at {', '.join(cur) or 'nothing (empty database)'}, this release needs "
                   f"{', '.join(want)}: run the migrations (alembic upgrade head)")


def guard() -> None:
    """Refuse to start when the database is reachable and behind the code."""
    from studio.db import DatabaseUnreachable, check_database, owner_engine
    try:
        check_database(owner_engine())
    except (DatabaseUnreachable, RuntimeError):
        return  # readiness reports it; liveness stays up
    ok, words = status()
    if not ok:
        raise SchemaBehind(f"Studio can't start: {words}")
