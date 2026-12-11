# SPDX-License-Identifier: AGPL-3.0-or-later
"""scripts/check_dco.py on a throwaway repository standing in for a pull request (open-source-release 1.3)."""
from __future__ import annotations

import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "check_dco.py"


def _git(repo, *args, name="Ada", email="ada@example.org"):
    return subprocess.run(["git", "-c", f"user.name={name}", "-c", f"user.email={email}",
                           "-c", "commit.gpgsign=false", *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


def _pr(tmp_path):
    repo = tmp_path / "pr"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("base\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return repo, _git(repo, "rev-parse", "HEAD")


def _commit(repo, msg, **who):
    f = repo / "a.txt"
    f.write_text(f.read_text() + msg + "\n")
    _git(repo, "add", ".", **who)
    _git(repo, "commit", "-qm", msg, **who)
    return _git(repo, "rev-parse", "HEAD")


def _check(repo, base):
    return subprocess.run([sys.executable, str(SCRIPT), base, "HEAD"], cwd=repo, capture_output=True, text=True)


def test_signed_commits_pass(tmp_path):
    repo, base = _pr(tmp_path)
    _commit(repo, "one\n\nSigned-off-by: Ada <ada@example.org>")
    _commit(repo, "two\n\nSigned-off-by: Ada Lovelace <ADA@example.org>")
    r = _check(repo, base)
    assert r.returncode == 0, r.stdout
    assert "2 commit(s) signed off" in r.stdout


def test_unsigned_commit_fails_naming_it(tmp_path):
    repo, base = _pr(tmp_path)
    _commit(repo, "signed\n\nSigned-off-by: Ada <ada@example.org>")
    sha = _commit(repo, "forgot to sign")
    r = _check(repo, base)
    assert r.returncode == 1
    assert f'{sha[:12]} "forgot to sign" by Ada <ada@example.org>: no Signed-off-by line' in r.stdout
    assert "signed\"" not in r.stdout


def test_sign_off_by_someone_else_fails(tmp_path):
    repo, base = _pr(tmp_path)
    sha = _commit(repo, "mine\n\nSigned-off-by: Bob <bob@example.org>")
    r = _check(repo, base)
    assert r.returncode == 1
    assert sha[:12] in r.stdout and "does not match the author <ada@example.org>" in r.stdout


def _baseline_file(tmp_path, sha):
    f = tmp_path / "history-baseline"
    f.write_text(f"# comment\n{sha}\n")
    return f


def _check_with(repo, base, baseline_file, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), base, "HEAD", "--baseline-file", str(baseline_file),
                           *extra], cwd=repo, capture_output=True, text=True)


def test_history_baseline_exempts_earlier_commits_only(tmp_path):
    repo, base = _pr(tmp_path)
    old = _commit(repo, "private history, never signed")
    f = _baseline_file(tmp_path, old)
    r = _check_with(repo, base, f)
    assert r.returncode == 0, r.stdout
    assert "commits up to it are exempt" in r.stdout and "0 commit(s) signed off" in r.stdout
    new = _commit(repo, "after the baseline, unsigned")
    r = _check_with(repo, base, f)
    assert r.returncode == 1
    assert f'{new[:12]} "after the baseline, unsigned"' in r.stdout
    assert "private history, never signed" not in r.stdout


def test_no_baseline_flag_checks_every_commit(tmp_path):
    repo, base = _pr(tmp_path)
    old = _commit(repo, "private history, never signed")
    r = _check_with(repo, base, _baseline_file(tmp_path, old), "--no-baseline")
    assert r.returncode == 1 and old[:12] in r.stdout


def test_baseline_missing_from_repository_exempts_nothing(tmp_path):
    # the public export: the private baseline commit is not in its history
    repo, base = _pr(tmp_path)
    sha = _commit(repo, "unsigned")
    r = _check_with(repo, base, _baseline_file(tmp_path, "0" * 40))
    assert r.returncode == 1 and sha[:12] in r.stdout


def test_malformed_baseline_file_is_an_error(tmp_path):
    repo, base = _pr(tmp_path)
    _commit(repo, "x\n\nSigned-off-by: Ada <ada@example.org>")
    f = tmp_path / "history-baseline"
    f.write_text("main\n")
    r = _check_with(repo, base, f)
    assert r.returncode != 0 and "40-character" in (r.stdout + r.stderr)
