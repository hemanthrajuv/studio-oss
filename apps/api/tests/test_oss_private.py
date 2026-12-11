# SPDX-License-Identifier: AGPL-3.0-or-later
"""Private-material scan and public export (open-source-release 2.1-2.3).

The owner's rule: the app is open source, the craft database is not. These tests prove the scan fails
the build on each kind of private material, that the tree is clean, and that the export leaves private
paths behind and reports zero findings.
"""
from __future__ import annotations

import importlib.util
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "check_private.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_private", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cp = _load()

CRAFT_PASSAGE = (
    "When the key light sits low and warm at the side of the face, the shadow side carries the scene; "
    "keep the fill a full three stops under so the eyes still read, then let the practical in the back "
    "of the room justify every bit of that warmth on the wall behind her."
)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "repo"
    (r / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "public-exclude.txt", r / "scripts" / "public-exclude.txt")
    assert cp.main(["--root", str(r), "add-term", "gpu-box-of-ada"]) == 0
    private = tmp_path / "private-craft"
    private.mkdir()
    (private / "course.md").write_text("# Lighting lesson\n\n" + CRAFT_PASSAGE + "\n")
    assert cp.main(["--root", str(r), "fingerprint", "--source", str(private)]) == 0
    (r / "media-licences.yaml").write_text(
        "- path: ok.png\n  licence: CC0-1.0\n  source: generated for the test\n")
    return r


def _scan(root, *files):
    s = cp.Scanner(root)
    return s.scan(root, list(files), check_paths=False)


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        p.write_bytes(text)
    else:
        p.write_text(text)
    return rel


@pytest.mark.parametrize("text, rule", [
    ('VOICE = "http://100.101.2.3:8191"\n', "vpn-address"),  # gitleaks:allow
    ('host = "gpu.tail1234.ts.net"\n', "vpn-hostname"),  # gitleaks:allow
    ("ssh dev@gpu-box-of-ada\n", "private-term"),
    ("contact: someone@gmail.com\n", "email"),  # gitleaks:allow
    ("open /Users/somebody/Documents/notes.md\n", "home-path"),  # gitleaks:allow
])
def test_each_pattern_is_caught_naming_file_and_line(root, text, rule):
    rel = _write(root, "apps/api/studio/leak.py", "# SPDX-License-Identifier: AGPL-3.0-or-later\n" + text)
    found = _scan(root, rel)
    assert any(f.startswith(f"{rel}:2: {rule}:") for f in found), found
    assert "gpu-box-of-ada" not in "".join(found)  # private words are never printed


def test_allowed_lines_and_example_domains_pass(root):
    rel = _write(root, "apps/api/tests/test_x.py", "\n".join([
        'REFUSED = "http://100.101.2.3:8188"  # gitleaks:allow',
        'RANGE = "100.64.0.0/10"',
        'USER = "ana@example.com"',
        'DEMO = "demo@studio.local"',
        'ROOT = "/home/studio/app/"',
    ]) + "\n")
    assert _scan(root, rel) == []


def test_text_from_the_private_craft_database_fails(root):
    rel = _write(root, "packs/lighting/entries/key.md", "---\nid: key\n---\n" + CRAFT_PASSAGE.upper() + "\n")
    found = _scan(root, rel)
    assert len(found) == 1 and "craft-database" in found[0] and found[0].startswith(rel + ":")


def test_craft_text_inside_a_database_file_fails(root):
    import sqlite3
    db = root / "library" / "library.sqlite"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("create table notes (body text)")
    con.execute("insert into notes values (?)", (CRAFT_PASSAGE,))
    con.commit()
    con.close()
    found = _scan(root, "library/library.sqlite")
    assert any("craft-database" in f for f in found), found


def test_any_other_database_file_fails(root):
    rel = _write(root, "craft/film.db", b"SQLite format 3\x00" + b"\x00" * 100)
    assert any("private-database" in f for f in cp.Scanner(root).scan_file(root, rel))


def test_starter_pack_text_written_fresh_passes(root):
    rel = _write(root, "packs/lighting/entries/key.md",
                 "---\nid: key\n---\nPut the main light to one side so the face has a lit half and a darker half.\n")
    assert _scan(root, rel) == []


def test_media_needs_a_licence_entry(root):
    ok = _write(root, "ok.png", b"\x89PNG\r\n\x1a\n")
    bad = _write(root, "apps/web/public/still.png", b"\x89PNG\r\n\x1a\n")
    found = _scan(root, ok, bad)
    assert found == [f"{bad}:0: media-licence: not listed in media-licences.yaml with a licence and source"]


def test_private_paths_fail_in_an_export_folder(root, tmp_path):
    out = tmp_path / "export"
    _write(out, ".claude/commands/x.md", "x\n")
    _write(out, "prototype/devbox/start.sh", "echo\n")
    found = cp.Scanner(root).scan(out, cp.folder_files(out), check_paths=True)
    assert {f.split(":")[0] for f in found} == {".claude/commands/x.md", "prototype/devbox/start.sh"}


def test_repository_tree_is_clean():
    """The tracked public files pass the scan (what the pull-request job runs)."""
    r = subprocess.run([sys.executable, str(SCRIPT)], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:]
    assert "craft fingerprints" in r.stdout and " 0 finding(s)" in r.stdout


@pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks not installed")
def test_gitleaks_rules_catch_vpn_patterns(tmp_path):
    f = tmp_path / "fixture.py"
    f.write_text('host = "http://100.101.2.3:8188"\nbox = "gpu.tail1234.ts.net"\nrange = "100.64.0.0/10"\n')  # gitleaks:allow
    rep = tmp_path / "r.json"
    r = subprocess.run(["gitleaks", "dir", str(tmp_path), "--config", str(REPO / ".gitleaks.toml"), "--no-banner",
                        "--report-format", "json", "--report-path", str(rep)], capture_output=True, text=True)
    assert r.returncode == 1
    import json
    rules = sorted(x["RuleID"] for x in json.loads(rep.read_text()))
    assert rules == ["vpn-address", "vpn-hostname"]


def test_export_dry_run_and_single_commit(tmp_path):
    """2.3: the export has no private folders, a zero-finding report, and (for real) one signed-off commit."""
    env = {"PATH": __import__("os").environ["PATH"], "HOME": str(tmp_path),
           "EXPORT_AUTHOR": "Studio maintainers <maintainers@example.org>",
           "EXPORT_ALLOW_NO_GITLEAKS": "0" if shutil.which("gitleaks") else "1"}
    dry = tmp_path / "dry"
    r = subprocess.run(["bash", str(REPO / "scripts" / "export-public.sh"), "--dry-run", str(dry)],
                       capture_output=True, text=True, env=env)
    report = (tmp_path / "dry.scan-report.txt").read_text()
    assert r.returncode == 0, report[-4000:]
    assert "RESULT: zero findings" in report and " 0 finding(s)" in report
    for private in (".claude", ".wolf", "prototype/devbox", "data", "craft", "CLAUDE.md"):
        assert not (dry / private).exists(), private
    assert (dry / "LICENSE").exists() and (dry / "apps/api/studio/main.py").exists()
    assert not (dry / ".git").exists()

    real = tmp_path / "real"
    r = subprocess.run(["bash", str(REPO / "scripts" / "export-public.sh"), str(real)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout[-3000:]
    log = subprocess.run(["git", "log", "--format=%an <%ae>%n%B"], cwd=real, capture_output=True, text=True).stdout
    assert subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=real, capture_output=True,
                          text=True).stdout.strip() == "1"
    assert "Signed-off-by: Studio maintainers <maintainers@example.org>" in log
