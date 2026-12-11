#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Developer Certificate of Origin check: every commit in a range is signed off by its author.

    python3 scripts/check_dco.py BASE HEAD      # e.g. origin/main HEAD, or the PR's base and head SHAs

Commits reachable from the recorded history baseline (.github/history-baseline, see
scripts/history_baseline.py) are exempt: the private history before it never ships. Every later commit is
checked; with --no-baseline, or in a repository without that commit, every commit in the range is.

A commit passes when its message has a `Signed-off-by: Name <email>` line whose email matches the
commit's author email (case ignored). Add one with `git commit -s`. Merge commits are skipped.
Exit 1 naming every commit that fails. Standard library only.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from history_baseline import FILE as BASELINE_FILE, baseline  # noqa: E402

SIGNOFF = re.compile(r"^Signed-off-by:\s*(?P<name>.+?)\s*<(?P<email>[^>]+)>\s*$", re.M)
SEP = "\x1e"


def commits(base: str, head: str, cwd: str | None = None, exclude: str | None = None) -> list[dict]:
    fmt = SEP.join(["%H", "%P", "%an", "%ae", "%s", "%B"]) + "\x1d"
    rng = [f"{base}..{head}"] + ([f"^{exclude}"] if exclude else [])
    out = subprocess.run(["git", "log", f"--format={fmt}", *rng], cwd=cwd, check=True,
                         capture_output=True, text=True).stdout
    found = []
    for rec in out.split("\x1d"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, name, email, subject, body = rec.split(SEP, 5)
        found.append({"sha": sha, "parents": parents.split(), "name": name, "email": email,
                      "subject": subject, "body": body})
    return found


def problem(c: dict) -> str | None:
    if len(c["parents"]) > 1:
        return None
    signoffs = [m.group("email").strip().lower() for m in SIGNOFF.finditer(c["body"])]
    if not signoffs:
        return "no Signed-off-by line"
    if c["email"].strip().lower() not in signoffs:
        return f"Signed-off-by does not match the author <{c['email']}>"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("base")
    ap.add_argument("head")
    ap.add_argument("--no-baseline", action="store_true", help="check every commit in the range")
    ap.add_argument("--baseline-file", type=Path, default=BASELINE_FILE, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    bad = []
    exempt = None if args.no_baseline else baseline(path=args.baseline_file)
    if exempt:
        print(f"history baseline {exempt[:12]}: commits up to it are exempt")
    checked = commits(args.base, args.head, exclude=exempt)
    for c in checked:
        why = problem(c)
        if why:
            bad.append(f"{c['sha'][:12]} \"{c['subject']}\" by {c['name']} <{c['email']}>: {why}")
    for line in bad:
        print(line)
    if bad:
        print(f"\n{len(bad)} commit(s) without a matching DCO sign-off. Sign them with "
              "`git commit -s` (or `git rebase --signoff {base}`), see CONTRIBUTING.md.".format(base=args.base),
              file=sys.stderr)
        return 1
    print(f"DCO ok ({len(checked)} commit(s) signed off)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
