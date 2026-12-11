# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m studio.doctor [--env FILE] [--offline]: what an install must change before it runs this release.

Run it from the release you are upgrading TO, against the settings you run now:
    docker run --rm --env-file deploy/.env.prod <prefix>/studio-api:<new version> python -m studio.doctor
or, with a settings file on disk:  python -m studio.doctor --env deploy/.env.prod --offline

It reports every required setting that is missing (with the release that made it required and that release's
upgrade note), and, unless --offline, whether the database is reachable, which migrations the upgrade will
run, and whether the object store accepts a write. Exit status: 0 nothing to change, 1 something must change.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from studio.ops import settings_check

OK, BAD, NOTE = "ok  ", "FIX ", "note"


def _settings(env: dict[str, str]) -> list[tuple[str, str]]:
    out = []
    for r in settings_check.missing(env):
        link = f" (required since {r.release}; see {r.notes})" if r.notes else f" (required since {r.release})"
        out.append((BAD, f"missing setting {r.describe()}{link}"))
    if not out:
        out.append((OK, f"all {len(settings_check.requirements())} required settings are set"))
    return out


def _pending_migrations() -> list[str]:
    """Names of the migrations between the database's revision and this release's head."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from studio.ops import schema
    script = ScriptDirectory.from_config(Config(str(schema.ALEMBIC_INI)))
    cur = schema.current()
    names = []
    for rev in script.iterate_revisions(schema.heads(), cur or "base"):
        if rev.revision not in cur:
            names.append(f"{rev.revision} {(rev.doc or '').splitlines()[0] if rev.doc else ''}".strip())
    return list(reversed(names))


def _live() -> list[tuple[str, str]]:
    from studio.ops.waiting import database_ready
    ok, words = database_ready()
    if not ok:
        return [(BAD, f"database not reachable: {words}")]
    out = [(OK, "database reachable")]
    try:
        pending = _pending_migrations()
    except Exception as e:  # noqa: BLE001 - an unknown revision: the database is newer than this release
        return out + [(BAD, f"can't plan the migrations ({type(e).__name__}: {e}); is the database from a "
                            f"newer release?")]
    if pending:
        out.append((NOTE, f"the upgrade will run {len(pending)} migration(s), once, before the new version "
                          f"serves:"))
        out += [(NOTE, f"  {name}") for name in pending]
    else:
        out.append((OK, "database schema is at this release's head"))
    try:
        from studio.ops.routes import probe_objects
        words = probe_objects()
        out.append((OK if words == "ok" else BAD, f"object store: {words}"))
    except Exception as e:  # noqa: BLE001
        out.append((BAD, f"object store: {type(e).__name__}: {e}"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m studio.doctor", description=__doc__.split("\n\n")[0])
    ap.add_argument("--env", type=pathlib.Path,
                    help="a settings file to check (its values only); default: this process's environment")
    ap.add_argument("--offline", action="store_true", help="check settings only; don't connect to anything")
    args = ap.parse_args(argv)
    from studio import __version__
    if args.env:
        if not args.env.exists():
            print(f"no such settings file: {args.env}", file=sys.stderr)
            return 2
        env = settings_check.read_dotenv(args.env)
    else:
        env = settings_check.environment(None)
    print(f"Studio {__version__} doctor")
    lines = _settings(env) + ([] if args.offline else _live())
    for tag, words in lines:
        print(f"  {tag} {words}")
    bad = sum(tag == BAD for tag, _ in lines)
    print(f"{bad} thing(s) to fix before upgrading" if bad else "nothing to fix")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
