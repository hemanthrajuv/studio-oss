# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wait for the database (before migrating) or for the schema (before serving), used by the Helm chart's
migration Job and init containers. Each prints what it is waiting for and exits non-zero on timeout."""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable


def wait(what: str, ready: Callable[[], tuple[bool, str]], argv: list[str] | None) -> None:
    ap = argparse.ArgumentParser(description=f"wait for {what}")
    ap.add_argument("--timeout", type=float, default=300, help="seconds before giving up (default 300)")
    ap.add_argument("--interval", type=float, default=2)
    args = ap.parse_args(argv)
    deadline, last = time.monotonic() + args.timeout, ""
    while True:
        ok, words = ready()
        if ok:
            print(f"{what}: {words}", flush=True)
            return
        if words != last:
            print(f"waiting for {what}: {words}", flush=True)
            last = words
        if time.monotonic() > deadline:
            print(f"gave up waiting for {what} after {args.timeout:.0f}s: {words}", file=sys.stderr)
            raise SystemExit(1)
        time.sleep(args.interval)


def database_ready() -> tuple[bool, str]:
    from studio.db import DatabaseUnreachable, check_database, owner_engine
    try:
        check_database(owner_engine())
        return True, "reachable"
    except (DatabaseUnreachable, RuntimeError) as e:
        return False, str(e).splitlines()[0][:200]


def schema_ready() -> tuple[bool, str]:
    from studio.ops import schema
    ok, words = database_ready()
    if not ok:
        return ok, words
    return schema.status()
