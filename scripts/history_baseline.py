#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The recorded history baseline (.github/history-baseline): the last commit of the private history.

    python3 scripts/history_baseline.py        # prints `^<sha>` to exclude it from a git log range,
                                               # or nothing when this repository does not contain it

Commits reachable from the baseline are exempt from the per-commit checks (DCO, gitleaks over history);
every later commit is checked. In a repository without that commit (the public single-commit export)
nothing is exempt. Standard library only.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / ".github" / "history-baseline"
SHA = re.compile(r"^[0-9a-f]{40}$")


def baseline(cwd: str | None = None, path: Path = FILE) -> str | None:
    """The baseline SHA if the file names one and this repository has that commit, else None."""
    if not path.exists():
        return None
    lines = [ln.strip() for ln in path.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    if len(lines) != 1 or not SHA.match(lines[0]):
        raise SystemExit(f"{path}: expected exactly one full 40-character commit SHA")
    sha = lines[0]
    found = subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=cwd, capture_output=True)
    return sha if found.returncode == 0 else None


def main() -> int:
    sha = baseline()
    if sha:
        print(f"^{sha}")
        print(f"history baseline {sha[:12]}: earlier commits are exempt", file=sys.stderr)
    else:
        print("no history baseline in this repository: every commit is checked", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
