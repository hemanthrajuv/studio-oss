# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 8.2 and 8.3: the commands packs/README.md and library/README.md document run as written.

Commands are read from the READMEs' code blocks, not copied here, so a README that drifts fails this test.
`uv run python` is run as this interpreter (the same environment uv gives). Library commands that write get
`--dir <a temporary copy>`, so the committed files are never written; `check` only reads and runs as written.
"""
import os
import re
import shlex
import shutil
import subprocess
import sys

import pytest

from studio.config import REPO_ROOT

API = REPO_ROOT / "apps" / "api"


def commands(readme, prefix: str) -> list[list[str]]:
    """Every line in a fenced block of `readme` that starts with `prefix`, without its trailing comment."""
    out, fence = [], False
    for line in (REPO_ROOT / readme).read_text().splitlines():
        if line.strip().startswith("```"):
            fence = not fence
            continue
        line = line.strip()
        if fence and line.startswith(prefix):
            out.append(shlex.split(re.sub(r"\s+#.*$", "", line)))
    assert out, f"{readme} documents no `{prefix}` command"
    return out


def run(argv, *, cwd=API, env=None):
    if argv[:3] == ["uv", "run", "python"]:
        argv = [sys.executable, *argv[3:]]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=300,
                          env={**os.environ, **(env or {})})


def test_packs_readme_commands_run_as_written():
    cmds = commands("packs/README.md", "uv run python -m studio.packs")
    assert {c[5] for c in cmds} >= {"test", "audit", "index"}
    for argv in cmds:
        r = run(argv)
        assert r.returncode == 0, f"{shlex.join(argv)}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"


@pytest.fixture
def lib(tmp_path):
    for name in ("library.sqlite", "library.sql"):
        shutil.copy(REPO_ROOT / "library" / name, tmp_path / name)
    return tmp_path


def test_library_readme_commands_run_as_written(lib, person):
    cmds = commands("library/README.md", "uv run python -m studio.library")
    names = [c[5] for c in cmds]
    assert {"build", "dump", "check", "import-packs", "import-defaults", "publish"} <= set(names)
    before = (REPO_ROOT / "library" / "library.sqlite").read_bytes()
    for argv in cmds:
        argv = [a for a in argv if a != "[--live]"]
        if argv[5] != "check":
            argv = argv[:5] + ["--dir", str(lib)] + argv[5:]
        if "--base" in argv:
            argv[argv.index("--base") + 1] = "HEAD"  # a ref every checkout has
        if "publish" in argv:
            argv[argv.index("<workspace>")] = person.company_id
            r = run(argv, env={"DATABASE_URL": os.environ["STUDIO_TEST_DATABASE_URL"]})
            # this workspace has no version 1.1, so publish refuses and says why (a real publish: test_library_publish)
            assert r.returncode == 1 and r.stderr.startswith("refused:"), r.stdout + r.stderr
            continue
        r = run(argv)
        assert r.returncode == 0, f"{shlex.join(argv)}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"
    assert (REPO_ROOT / "library" / "library.sqlite").read_bytes() == before


def test_library_readme_setup_and_diff_driver():
    assert any("make setup" == line.strip() for line in (REPO_ROOT / "library/README.md").read_text().splitlines())
    r = run(["make", "-n", "setup"], cwd=REPO_ROOT)
    assert r.returncode == 0 and "git config diff.sqlite3.textconv scripts/sqlite-textconv" in r.stdout
    assert "library/*.sqlite diff=sqlite3 merge=binary" in (REPO_ROOT / ".gitattributes").read_text()
    r = run([str(REPO_ROOT / "scripts" / "sqlite-textconv"), str(REPO_ROOT / "library" / "library.sqlite")])
    assert r.returncode == 0 and "CREATE TABLE prompt_versions" in r.stdout
