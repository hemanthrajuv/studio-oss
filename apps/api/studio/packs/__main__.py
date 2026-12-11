# SPDX-License-Identifier: AGPL-3.0-or-later
"""`python -m studio.packs test|index|audit [path]`; see studio/packs/__init__.py."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

from studio.config import REPO_ROOT


def default_root() -> pathlib.Path:
    return pathlib.Path(os.environ.get("STUDIO_PACKS_ROOT") or REPO_ROOT / "packs")


def cmd_test(args: argparse.Namespace) -> int:
    from studio.packs.checks import run
    runs = run(args.path)
    failed = 0
    for pr in runs:
        for r in pr.results:
            if not r.ok or args.verbose:
                print(r)
        failed += not pr.ok
        if not args.verbose:
            tests = sum(1 for r in pr.results if r.rule != "format")
            print(f"{'ok  ' if pr.ok else 'FAIL'} {pr.report.name}: {len(pr.report.entries)} entries, "
                  f"{tests} test result(s)")
    print(f"{len(runs) - failed} of {len(runs)} pack(s) passed" + (f", {failed} failed" if failed else ""))
    return 1 if failed or not runs else 0


def cmd_index(args: argparse.Namespace) -> int:
    from studio.packs.index import build
    idx = build(args.path)
    text = json.dumps(idx.as_dict(), indent=2, ensure_ascii=False)
    if args.out:
        pathlib.Path(args.out).write_text(text + "\n")
        print(f"{len(idx.entries)} entries from {sum(p['status'] == 'ok' for p in idx.packs)} pack(s) "
              f"written to {args.out}", file=sys.stderr)
    else:
        print(text)
    bad = [p for p in idx.packs if p["status"] != "ok"]
    for p in bad:
        print(f"skipped {p['name']}: {p['error']}", file=sys.stderr)
    return 1 if bad else 0


def cmd_audit(args: argparse.Namespace) -> int:
    from studio.packs.audit import audit
    problems, checked = audit(args.path, licence=args.licence, require_urls=args.require_urls,
                              only=set(args.only) if args.only else None)
    for p in problems:
        print(p)
    print(f"{checked} entries checked, {len(problems)} problem(s)")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m studio.packs", description="Content pack tools")
    sub = parser.add_subparsers(dest="command", required=True)
    t = sub.add_parser("test", help="validate packs and run their tests (no real model)")
    t.add_argument("-v", "--verbose", action="store_true", help="print passing results too")
    i = sub.add_parser("index", help="print the craft index rows built from the packs, as JSON")
    i.add_argument("--out", help="write the JSON to this file instead of stdout")
    a = sub.add_parser("audit", help="check every pack's licence and that every entry cites a source")
    a.add_argument("--licence", default="CC-BY-4.0")
    a.add_argument("--require-urls", action="store_true", help="every source must also carry a link")
    a.add_argument("--only", nargs="*", help="audit only these pack names")
    for p in (t, i, a):
        p.add_argument("path", nargs="?", type=pathlib.Path, default=default_root(),
                       help="a packs folder or one pack folder (default: the repo's packs/)")
    args = parser.parse_args(argv)
    try:
        return {"test": cmd_test, "index": cmd_index, "audit": cmd_audit}[args.command](args)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
