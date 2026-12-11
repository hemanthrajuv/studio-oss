#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Private-material scan: fails when anything private would reach the public repository.

    python3 scripts/check_private.py                 # every tracked public file (what a PR runs)
    python3 scripts/check_private.py FILE...         # only these files
    python3 scripts/check_private.py --dir EXPORT    # a whole folder, e.g. the public export
    python3 scripts/check_private.py add-term WORD   # keep a private word out (stored only as a hash)
    python3 scripts/check_private.py fingerprint --source DIR [--source DIR ...]
                                                     # rebuild the craft-database fingerprints

Rules (each finding names the file, line and rule; private words are never printed):

  private-path      a path from scripts/public-exclude.txt is present (export folders only)
  vpn-address       an address in the shared 100.64.0.0/10 range (VPN mesh addresses)
  vpn-hostname      a *.ts.net host name
  private-term      a word whose SHA-256 is in scripts/private-scan/terms.sha256 (personal host names,
                    names, account handles); kept as hashes so the list itself leaks nothing
  email             an address outside the allowed example and project domains
  home-path         an absolute home folder such as /Users/<name>/
  craft-database    text shared with the private craft database: 8-word shingles whose hashes are in
                    scripts/private-scan/craft.fingerprints (the owner rebuilds them with `fingerprint`
                    from the private sources; the public repo ships only the starter packs)
  private-database  a database file other than the shipped starter library (library/library.sqlite)
  media-licence     a media file not listed in media-licences.yaml with its licence and source

A line holding `gitleaks:allow` is skipped by the line rules (not by the craft-database rule), for test
data such as a refused address. SQLite files are scanned through their text values.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import pathlib
import re
import sqlite3
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCAN_DIR = "scripts/private-scan"
ALLOW = "gitleaks:allow"
SHINGLE = 8
SAMPLE_MOD = 4          # keep one shingle hash in four (by value), so the fingerprint file stays small
CRAFT_THRESHOLD = 2     # sampled shingles a file may share by chance before it fails
SHIPPED_DATABASES = {"library/library.sqlite"}
DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".duckdb"}
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".webm", ".mov", ".mkv", ".wav", ".mp3",
                  ".flac", ".ogg", ".m4a", ".aac", ".exr", ".tif", ".tiff", ".blend", ".glb"}
ALLOWED_EMAIL_DOMAINS = re.compile(
    r"(^|\.)(example\.(com|org|net)|example|test|invalid|local|localhost|users\.noreply\.github\.com)$", re.I)

CGNAT = ipaddress.ip_network("100.64.0.0/10")
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\d.]|/\d)")
TSNET = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net\b", re.I)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
HOME = re.compile(r"(?:/Users/|/home/)(?!(?:runner|studio|user|you|me|example|<)[/\s])[A-Za-z][\w.-]*/")
TOKEN = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")
WORD = re.compile(r"[a-z0-9]+")


# ---------------------------------------------------------------------------------------------- lists
def load_excludes(root: pathlib.Path) -> list[str]:
    f = root / "scripts" / "public-exclude.txt"
    if not f.exists():
        return []
    return [ln.strip() for ln in f.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def excluded(rel: str, excludes: list[str]) -> bool:
    return any(rel.startswith(e) if e.endswith("/") else rel == e for e in excludes)


def _hash_list(path: pathlib.Path) -> set[str]:
    if not path.exists():
        return set()
    return {ln.split()[0] for ln in path.read_text().splitlines() if ln.strip() and not ln.startswith("#")}


def term_hash(word: str) -> str:
    return hashlib.sha256(word.strip().lower().encode()).hexdigest()


def shingle_hashes(text: str) -> list[tuple[str, int]]:
    """Sampled hashes of the text's 8-word shingles, with the 1-based line each starts on."""
    words: list[tuple[str, int]] = []
    for n, line in enumerate(text.lower().splitlines(), 1):
        words.extend((w, n) for w in WORD.findall(line))
    out = []
    for i in range(len(words) - SHINGLE + 1):
        h = hashlib.sha256(" ".join(w for w, _ in words[i:i + SHINGLE]).encode()).hexdigest()[:16]
        if int(h, 16) % SAMPLE_MOD == 0:
            out.append((h, words[i][1]))
    return out


def load_media_licences(root: pathlib.Path) -> dict[str, dict]:
    f = root / "media-licences.yaml"
    if not f.exists():
        return {}
    # a tiny reader for the flat file format (`- path: ...` / `  licence: ...` / `  source: ...`)
    out: dict[str, dict] = {}
    cur: dict | None = None
    for line in f.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"\s*-?\s*(path|licence|source|note):\s*(.*?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip("'\"")
        if line.lstrip().startswith("- "):
            cur = {}
        if cur is not None:
            cur[key] = val
            if key == "path":
                out[val] = cur
    return out


# ---------------------------------------------------------------------------------------------- reading
def read_text(path: pathlib.Path) -> str | None:
    data = path.read_bytes()
    if data.startswith(b"SQLite format 3\x00"):
        try:
            return sqlite_text(path)
        except sqlite3.Error:
            return None  # unreadable database: the private-database rule still names it
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def sqlite_text(path: pathlib.Path) -> str:
    """Every text value in the database, one per line, read-only."""
    lines: list[str] = []
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        tables = [r[0] for r in con.execute("select name from sqlite_master where type = 'table'")]
        for t in tables:
            for row in con.execute(f'select * from "{t}"'):
                lines.extend(v for v in row if isinstance(v, str))
    finally:
        con.close()
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- scan
class Scanner:
    def __init__(self, root: pathlib.Path = ROOT):
        self.root = root
        self.excludes = load_excludes(root)
        self.terms = _hash_list(root / SCAN_DIR / "terms.sha256")
        self.craft = _hash_list(root / SCAN_DIR / "craft.fingerprints")
        self.media = load_media_licences(root)

    def scan_file(self, base: pathlib.Path, rel: str) -> list[str]:
        path = base / rel
        found: list[str] = []
        suffix = pathlib.PurePosixPath(rel).suffix.lower()
        if suffix in DATABASE_SUFFIXES and rel not in SHIPPED_DATABASES:
            found.append(f"{rel}:0: private-database: database files other than the starter library never ship")
        if suffix in MEDIA_SUFFIXES:
            entry = self.media.get(rel)
            if not entry or not entry.get("licence") or not entry.get("source"):
                found.append(f"{rel}:0: media-licence: not listed in media-licences.yaml with a licence and source")
            return found
        text = read_text(path)
        if text is None:
            return found
        for n, line in enumerate(text.splitlines(), 1):
            if ALLOW in line:
                continue
            for m in IPV4.finditer(line):
                try:
                    if ipaddress.ip_address(m.group(1)) in CGNAT:
                        found.append(f"{rel}:{n}: vpn-address: an address in the shared 100.64.0.0/10 range")
                except ValueError:
                    pass
            if TSNET.search(line):
                found.append(f"{rel}:{n}: vpn-hostname: a *.ts.net host name")
            for m in EMAIL.finditer(line):
                if not ALLOWED_EMAIL_DOMAINS.search(m.group(1)):
                    found.append(f"{rel}:{n}: email: an address outside the example and project domains")
            if HOME.search(line):
                found.append(f"{rel}:{n}: home-path: an absolute home folder")
            if self.terms and any(term_hash(t) in self.terms for t in TOKEN.findall(line.lower())):
                found.append(f"{rel}:{n}: private-term: a word on the private list (scripts/private-scan/terms.sha256)")
        if self.craft:
            hits = [(h, n) for h, n in shingle_hashes(text) if h in self.craft]
            if len({h for h, _ in hits}) >= CRAFT_THRESHOLD:
                found.append(f"{rel}:{hits[0][1]}: craft-database: {len({h for h, _ in hits})} "
                             "passages match the private craft database")
        return found

    def scan(self, base: pathlib.Path, files: list[str], check_paths: bool) -> list[str]:
        findings: list[str] = []
        for rel in files:
            if excluded(rel, self.excludes):
                if check_paths:
                    findings.append(f"{rel}:0: private-path: listed in scripts/public-exclude.txt")
                continue
            if rel.startswith(SCAN_DIR + "/"):
                continue  # the hash lists themselves
            if (base / rel).is_file():
                findings.extend(self.scan_file(base, rel))
        return findings


def tracked_files(root: pathlib.Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True).stdout
    return [p for p in out.decode().split("\0") if p]


def folder_files(base: pathlib.Path) -> list[str]:
    return sorted(str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*")
                  if p.is_file() and ".git" not in p.relative_to(base).parts)


# ---------------------------------------------------------------------------------------------- commands
def cmd_fingerprint(root: pathlib.Path, sources: list[str]) -> int:
    hashes: set[str] = set()
    files = 0
    for src in sources:
        for p in sorted(pathlib.Path(src).expanduser().rglob("*")):
            if not p.is_file():
                continue
            try:
                text = read_text(p)
            except (OSError, sqlite3.Error):
                continue
            if text:
                files += 1
                hashes.update(h for h, _ in shingle_hashes(text))
    out = root / SCAN_DIR / "craft.fingerprints"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# Sampled 8-word shingle hashes of the private craft database (see scripts/check_private.py).\n"
                   "# Rebuilt by the owner from the private sources; the sources are never committed.\n"
                   + "".join(h + "\n" for h in sorted(hashes)))
    print(f"wrote {len(hashes)} fingerprints from {files} file(s) to {out.relative_to(root)}")
    return 0


def cmd_add_term(root: pathlib.Path, word: str) -> int:
    f = root / SCAN_DIR / "terms.sha256"
    f.parent.mkdir(parents=True, exist_ok=True)
    have = _hash_list(f)
    h = term_hash(word)
    if h in have:
        print("already listed")
        return 0
    if not f.exists():
        f.write_text("# SHA-256 of private words (lower case): personal host names, names, handles.\n")
    with f.open("a") as fh:
        fh.write(h + "\n")
    print("added")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if "--root" in argv:
        i = argv.index("--root")
        root = pathlib.Path(argv[i + 1])
        del argv[i:i + 2]
    if argv[:1] == ["add-term"]:
        return cmd_add_term(root, argv[1])
    if argv[:1] == ["fingerprint"]:
        ap = argparse.ArgumentParser(prog="check_private.py fingerprint")
        ap.add_argument("--source", action="append", required=True)
        return cmd_fingerprint(root, ap.parse_args(argv[1:]).source)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--dir", help="scan every file under this folder (an export)")
    ap.add_argument("--report", help="also write the findings and a summary to this file")
    args = ap.parse_args(argv)
    scanner = Scanner(root)
    if args.dir:
        base = pathlib.Path(args.dir)
        files, check_paths = folder_files(base), True
    else:
        base = root
        files, check_paths = (args.files or tracked_files(root)), False
    findings = scanner.scan(base, files, check_paths)
    summary = (f"private-material scan: {len(files)} file(s), {len(findings)} finding(s); "
               f"{len(scanner.terms)} private terms, {len(scanner.craft)} craft fingerprints, "
               f"{len(scanner.media)} media entries")
    for f in findings:
        print(f)
    print(summary)
    if args.report:
        pathlib.Path(args.report).write_text("\n".join([*findings, summary]) + "\n")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
