#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Licence header check: every public file carries the licence its folder requires.

    python3 scripts/check_headers.py            # check every tracked public file; exit 1 on a problem
    python3 scripts/check_headers.py --fix      # add missing headers (never changes a wrong one)
    python3 scripts/check_headers.py FILE...    # check only these files (CI passes a PR's changed files)

Folder rules (the longest matching prefix wins):

    packs/                          CC-BY-4.0          content packs
    packages/studio-plugin-sdk/     MIT                so vendor plugins are not bound by the AGPL
    plugins/template-provider/      MIT-0              authors license their copy as they like
    everything else                 AGPL-3.0-or-later  core

Source files (Python, TypeScript, JavaScript, CSS, shell, Dockerfiles, Makefiles, and every YAML or
Markdown file under packs/) must carry an inline `SPDX-License-Identifier:` line in their first lines.
Other files (JSON, lock files, media, docs) may instead be covered by an annotation in REUSE.toml.
Paths listed in scripts/public-exclude.txt are private and are not checked.
Standard library only, so it runs before any dependency is installed.
"""
from __future__ import annotations

import argparse
import fnmatch
import pathlib
import re
import subprocess
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CORE = "AGPL-3.0-or-later"
RULES: list[tuple[str, str]] = [
    ("packs/", "CC-BY-4.0"),
    ("packages/studio-plugin-sdk/", "MIT"),
    ("plugins/template-provider/", "MIT-0"),
]
HEAD_LINES = 12
SPDX = re.compile(r"SPDX-License-Identifier:\s*([A-Za-z0-9.+\- ()]+?)\s*(?:-->|\*/)?\s*$")

HASH = "# SPDX-License-Identifier: {}"
SLASH = "// SPDX-License-Identifier: {}"
STYLES: dict[str, str] = {
    ".py": HASH, ".sh": HASH, ".yaml": HASH, ".yml": HASH, ".toml": HASH, ".ini": HASH,
    ".mako": HASH, ".ts": SLASH, ".tsx": SLASH, ".js": SLASH, ".mjs": SLASH, ".cjs": SLASH,
    ".css": "/* SPDX-License-Identifier: {} */", ".md": "<!-- SPDX-License-Identifier: {} -->",
    ".html": "<!-- SPDX-License-Identifier: {} -->",
}
NAMED = {"Dockerfile": HASH, "Makefile": HASH}
CODE = {".py", ".sh", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".css", ".mako"}
PACK_TEXT = {".yaml", ".yml", ".md"}
LICENCE_FILES = {"LICENSE", "LICENSE.txt", "COPYING", "NOTICE"}


def expected_licence(rel: str) -> str:
    best = ("", CORE)
    for prefix, lic in RULES:
        if rel.startswith(prefix) and len(prefix) > len(best[0]):
            best = (prefix, lic)
    return best[1]


def load_excludes(root: pathlib.Path = ROOT) -> list[str]:
    f = root / "scripts" / "public-exclude.txt"
    if not f.exists():
        return []
    return [ln.strip() for ln in f.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def excluded(rel: str, excludes: list[str]) -> bool:
    return any(rel.startswith(e) if e.endswith("/") else rel == e for e in excludes)


def needs_inline(rel: str, root: pathlib.Path = ROOT) -> bool:
    p = pathlib.PurePosixPath(rel)
    if p.name in NAMED or p.suffix in CODE:
        return True
    if rel.startswith("packs/") and p.suffix in PACK_TEXT:
        return True
    return _shebang(root / rel)


def _shebang(path: pathlib.Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def inline_licence(path: pathlib.Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as f:
            for _ in range(HEAD_LINES):
                line = f.readline()
                if not line:
                    break
                m = SPDX.search(line)
                if m:
                    return m.group(1).strip()
    except (UnicodeDecodeError, OSError):
        return None
    return None


def load_annotations(root: pathlib.Path = ROOT) -> list[tuple[list[str], str, str]]:
    f = root / "REUSE.toml"
    if not f.exists():
        return []
    data = tomllib.loads(f.read_text())
    out = []
    for a in data.get("annotations", []):
        paths = a.get("path", [])
        out.append(([paths] if isinstance(paths, str) else list(paths), a.get("SPDX-License-Identifier", ""),
                    a.get("precedence", "aggregate")))
    return out


def annotated_licence(rel: str, annotations, only: str | None = None) -> str | None:
    for patterns, lic, precedence in annotations:
        if only and precedence != only:
            continue
        for pat in patterns:
            # REUSE globs: ** crosses folders, * stays inside one
            rx = re.escape(pat).replace(r"\*\*", "\0").replace(r"\*", "[^/]*").replace("\0", ".*")
            if re.fullmatch(rx, rel) or fnmatch.fnmatchcase(rel, pat):
                return lic
    return None


def check_file(rel: str, root: pathlib.Path = ROOT, annotations=None) -> str | None:
    """None when the file is fine, else the problem in words."""
    path = root / rel
    want = expected_licence(rel)
    if pathlib.PurePosixPath(rel).name in LICENCE_FILES:
        return None
    annotations = annotations if annotations is not None else load_annotations(root)
    if annotated_licence(rel, annotations, only="override"):
        return None  # third-party file kept under its own licence (listed in THIRD_PARTY_NOTICES.md)
    found = inline_licence(path)
    if found is None and not needs_inline(rel, root):
        found = annotated_licence(rel, annotations)
        if found is None:
            return f"no SPDX header and no REUSE.toml annotation (expected {want})"
    if found is None:
        return f"missing SPDX header (expected {want})"
    if found != want:
        return f"licence {found} but files here must be {want}"
    return None


def header_line(rel: str, licence: str, root: pathlib.Path = ROOT) -> str | None:
    p = pathlib.PurePosixPath(rel)
    style = NAMED.get(p.name) or STYLES.get(p.suffix)
    if style is None and _shebang(root / rel):
        style = HASH
    return style.format(licence) if style else None


def add_header(path: pathlib.Path, rel: str, root: pathlib.Path = ROOT) -> bool:
    """Insert the folder's header. Keeps a shebang (and Python coding line) first, and puts a Markdown
    header inside YAML front matter so parsers that expect `---` on line 1 keep working."""
    line = header_line(rel, expected_licence(rel), root)
    if line is None:
        return False
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if rel.endswith(".md") and lines and lines[0].rstrip() == "---":
        lines.insert(1, HASH.format(expected_licence(rel)) + "\n")
    else:
        at = 0
        if lines and lines[0].startswith("#!"):
            at = 1
            if len(lines) > 1 and re.match(r"#.*coding[:=]", lines[1]):
                at = 2
        lines.insert(at, line + "\n")
    path.write_text("".join(lines), encoding="utf-8")
    return True


def tracked_files(root: pathlib.Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True).stdout
    return [p for p in out.decode().split("\0") if p and (root / p).is_file()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="repo-relative files (default: every tracked public file)")
    ap.add_argument("--fix", action="store_true", help="add missing headers")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    excludes = load_excludes(root)
    annotations = load_annotations(root)
    files = args.files or tracked_files(root)
    problems = []
    for rel in files:
        rel = rel.replace("\\", "/")
        if excluded(rel, excludes) or not (root / rel).is_file():
            continue
        problem = check_file(rel, root, annotations)
        if problem and args.fix and "missing SPDX header" in problem and add_header(root / rel, rel, root):
            problem = check_file(rel, root, annotations)
        if problem:
            problems.append(f"{rel}: {problem}")
    for p in problems:
        print(p)
    if problems:
        print(f"\n{len(problems)} file(s) fail the licence header check. "
              "Run `python3 scripts/check_headers.py --fix` to add missing headers.", file=sys.stderr)
        return 1
    print(f"licence headers ok ({len(files)} files checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
