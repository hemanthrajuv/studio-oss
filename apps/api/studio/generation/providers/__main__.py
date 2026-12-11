# SPDX-License-Identifier: AGPL-3.0-or-later
"""Provider maintenance commands.

    python -m studio.generation.providers rotate-key
        Re-encrypt every saved provider key from STUDIO_OLD_SECRET_KEY to the current STUDIO_SECRET_KEY.
    python -m studio.generation.providers list
        The providers found, with their load errors.
"""
from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m studio.generation.providers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rotate-key", help="re-encrypt saved keys from STUDIO_OLD_SECRET_KEY to STUDIO_SECRET_KEY")
    sub.add_parser("list", help="list providers and load errors")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        from studio.generation.providers import registry
        for e in registry.entries().values():
            state = "loaded" if e.loaded else f"unavailable: {e.error}"
            print(f"{e.id:12} {e.origin:12} {state}")
        return 0

    old = os.environ.get("STUDIO_OLD_SECRET_KEY")
    if not old:
        print("Set STUDIO_OLD_SECRET_KEY to the key the secrets were saved with.", file=sys.stderr)
        return 2
    from studio.config import get_settings
    from studio.db import owner_session
    from studio.generation.providers import credentials
    with owner_session() as db, db.begin():
        n = credentials.rotate(db, old, get_settings().secret_key)
    print(f"re-encrypted {n} provider key(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
