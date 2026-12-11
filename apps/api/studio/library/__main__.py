# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m studio.library <command>: see the package docstring and library/README.md."""
from __future__ import annotations

import argparse
import pathlib
import sys

from studio.library import tool


def cmd_build(args: argparse.Namespace) -> int:
    wrote = tool.build(args.dir, force=args.force)
    print(f"{'wrote' if wrote else 'unchanged'}: {tool.sqlite_path(args.dir)}")
    return 0


def cmd_dump(args: argparse.Namespace) -> int:
    text = tool.dump_text(tool.sqlite_path(args.dir))
    if args.stdout:
        sys.stdout.write(text)
    else:
        tool.sql_path(args.dir).write_text(text, encoding="utf-8")
        print(f"wrote: {tool.sql_path(args.dir)}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from studio.library.check import check
    problems = check(args.dir, base=args.base, packs_root=args.packs, registered=not args.no_registered)
    for p in problems:
        print(f"FAIL {p}")
    print(f"library check: {len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_import_packs(args: argparse.Namespace) -> int:
    from studio.library.imports import import_packs
    added = import_packs(args.path, args.dir)
    for line in added:
        print(f"added {line}")
    print(f"import-packs: {len(added)} new version(s)")
    return 0


def cmd_import_defaults(args: argparse.Namespace) -> int:
    from studio.library.imports import import_defaults
    added = import_defaults(args.dir)
    for line in added:
        print(f"added {line}")
    print(f"import-defaults: {len(added)} new prompt(s)")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    from studio.library.publish import PublishRefused, publish
    try:
        line = publish(args.prompt, args.version, company=args.company, live=args.live,
                       database_url=args.database_url, directory=args.dir)
    except PublishRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(f"published {line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m studio.library")
    ap.add_argument("--dir", type=pathlib.Path, default=None,
                    help="folder holding library.sqlite and library.sql (default: the repo's library/)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("build", help="rebuild library.sqlite from library.sql")
    p.add_argument("--force", action="store_true", help="write the file even when its rows are unchanged")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("dump", help="rewrite library.sql from library.sqlite (canonical, sorted)")
    p.add_argument("--stdout", action="store_true", help="print instead of writing library.sql")
    p.set_defaults(func=cmd_dump)

    p = sub.add_parser("check", help="fail on drift, a dirty file, rewritten rows, pack drift or missing keys")
    p.add_argument("--base", default=None, help="git ref to compare against for append-only rows")
    p.add_argument("--packs", type=pathlib.Path, default=None, help="packs folder (default: the repo's packs/)")
    p.add_argument("--no-registered", action="store_true", help="skip the registered-prompt-key check")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("import-packs", help="new library versions for changed pack prompts and rubrics")
    p.add_argument("path", nargs="?", type=pathlib.Path, default=None)
    p.set_defaults(func=cmd_import_packs)

    p = sub.add_parser("import-defaults", help="v1 for new code-registered prompt keys")
    p.set_defaults(func=cmd_import_defaults)

    p = sub.add_parser("publish", help="publish a company's winning version as the next library version")
    p.add_argument("prompt")
    p.add_argument("version", help="the company version's label (e.g. 6.1) or id")
    p.add_argument("--company", required=True, help="the workspace: its id, or its exact name")
    p.add_argument("--live", action="store_true", help="make it the library default for new companies")
    p.add_argument("--database-url", default=None, help="default: DATABASE_URL, then STUDIO_DATABASE_URL")
    p.set_defaults(func=cmd_publish)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
