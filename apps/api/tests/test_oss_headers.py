# SPDX-License-Identifier: AGPL-3.0-or-later
"""scripts/check_headers.py: the per-folder SPDX rules (open-source-release 1.1, 1.2)."""
from __future__ import annotations

import importlib.util
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "check_headers.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_headers", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ch = _load()


@pytest.fixture
def tree(tmp_path):
    shutil.copy(REPO / "REUSE.toml", tmp_path / "REUSE.toml")
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "public-exclude.txt", tmp_path / "scripts" / "public-exclude.txt")

    def write(rel: str, text: str) -> str:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return rel

    return tmp_path, write


def run(root, *files):
    return ch.main(["--root", str(root), *files])


def test_folder_rules():
    assert ch.expected_licence("apps/api/studio/main.py") == "AGPL-3.0-or-later"
    assert ch.expected_licence("packs/camera-presets/pack.yaml") == "CC-BY-4.0"
    assert ch.expected_licence("packages/studio-plugin-sdk/src/studio_plugin_sdk/contract.py") == "MIT"
    assert ch.expected_licence("plugins/template-provider/src/x.py") == "MIT-0"


def test_file_without_header_fails_naming_it(tree, capsys):
    root, write = tree
    bad = write("apps/api/studio/new_thing.py", '"""No header."""\n')
    ts = write("apps/web/src/New.tsx", "export const x = 1;\n")
    assert run(root, bad, ts) == 1
    out = capsys.readouterr().out
    assert "apps/api/studio/new_thing.py: missing SPDX header (expected AGPL-3.0-or-later)" in out
    assert "apps/web/src/New.tsx: missing SPDX header" in out


def test_pack_file_with_core_licence_fails(tree, capsys):
    root, write = tree
    rel = write("packs/demo/pack.yaml", "# SPDX-License-Identifier: AGPL-3.0-or-later\nid: demo\n")
    assert run(root, rel) == 1
    assert "packs/demo/pack.yaml: licence AGPL-3.0-or-later but files here must be CC-BY-4.0" in capsys.readouterr().out


def test_pack_file_without_header_fails_even_though_annotated(tree):
    root, write = tree
    rel = write("packs/demo/entries/a.yaml", "id: a\n")
    assert run(root, rel) == 1


def test_correct_files_pass(tree):
    root, write = tree
    files = [
        write("apps/api/studio/ok.py", "#!/usr/bin/env python3\n# SPDX-License-Identifier: AGPL-3.0-or-later\n"),
        write("apps/web/src/Ok.tsx", "// SPDX-License-Identifier: AGPL-3.0-or-later\n'use client';\n"),
        write("packs/demo/pack.yaml", "# SPDX-License-Identifier: CC-BY-4.0\nid: demo\n"),
        write("packs/demo/entries/n.md", "---\n# SPDX-License-Identifier: CC-BY-4.0\nid: n\n---\nBody\n"),
        write("packages/studio-plugin-sdk/src/a.py", "# SPDX-License-Identifier: MIT\n"),
        write("plugins/template-provider/src/a.py", "# SPDX-License-Identifier: MIT-0\n"),
        write("docs/guide.md", "# Guide\n"),            # covered by the REUSE.toml annotation
        write("apps/web/package.json", "{}\n"),           # JSON cannot carry a header
    ]
    assert run(root, *files) == 0


def test_private_paths_are_not_checked(tree):
    root, write = tree
    assert run(root, write(".claude/commands/x.py", "print(1)\n"), write("prototype/devbox/a.sh", "echo\n")) == 0


def test_fix_adds_headers_keeping_shebang_and_front_matter(tree):
    root, write = tree
    sh = write("scripts/run.sh", "#!/bin/sh\necho hi\n")
    md = write("packs/demo/entries/n.md", "---\nid: n\n---\nBody\n")
    assert ch.main(["--root", str(root), "--fix", sh, md]) == 0
    assert (root / sh).read_text().splitlines()[:2] == ["#!/bin/sh", "# SPDX-License-Identifier: AGPL-3.0-or-later"]
    assert (root / md).read_text() == "---\n# SPDX-License-Identifier: CC-BY-4.0\nid: n\n---\nBody\n"


def test_repository_tree_passes():
    """1.2: every tracked public file carries the right header (what the CI job runs)."""
    r = subprocess.run([sys.executable, str(SCRIPT)], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:]


def test_a_commit_adding_a_headerless_file_fails(tmp_path):
    """1.2: the CI job checks the files a commit adds; a new file without a header fails naming it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "scripts").mkdir()
    shutil.copy(SCRIPT, repo / "scripts" / "check_headers.py")
    shutil.copy(REPO / "scripts" / "public-exclude.txt", repo / "scripts" / "public-exclude.txt")
    shutil.copy(REPO / "REUSE.toml", repo / "REUSE.toml")
    subprocess.run([*git, "add", "."], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "base"], cwd=repo, check=True)
    (repo / "apps").mkdir()
    (repo / "apps" / "new.py").write_text("print('no header')\n")
    subprocess.run([*git, "add", "."], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "no header"], cwd=repo, check=True)
    changed = subprocess.run(["git", "diff", "--name-only", "--diff-filter=AM", "HEAD~1", "HEAD"], cwd=repo,
                             capture_output=True, text=True, check=True).stdout.split()
    r = subprocess.run([sys.executable, "scripts/check_headers.py", *changed], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1
    assert "apps/new.py: missing SPDX header" in r.stdout
