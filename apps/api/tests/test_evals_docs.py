# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 7.2: the offline eval commands library/README.md and docs/technical.md document run as written.

Commands are read from the documents' code blocks, so a document that drifts fails here. Record commands (which
call real models) are only checked to be documented, never run. Each command runs in a temporary folder, so
its eval-report.json never lands in the repository.
"""
import json
import shlex

from test_learning_docs import commands, run

PREFIX = "uv run python -m studio.evals offline"


def _runnable(argv):
    return "--record" not in argv and not any(a.startswith("<") for a in argv)


def test_library_readme_offline_command_runs_as_written(tmp_path):
    cmds = commands("library/README.md", PREFIX)
    assert any(_runnable(c) for c in cmds)
    for argv in filter(_runnable, cmds):
        r = run(argv, cwd=tmp_path, env={"STUDIO_ENV": "test"})
        assert r.returncode == 0, f"{shlex.join(argv)}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"
        body = json.loads((tmp_path / "eval-report.json").read_text())
        assert body["ok"] and body["sets"]


def test_technical_md_offline_commands_run_as_written(tmp_path):
    cmds = [c[3:] for c in commands("docs/technical.md", "cd apps/api && " + PREFIX)]   # drop `cd apps/api &&`
    assert any("--record" in c for c in cmds), "the record command is documented"
    runnable = [c for c in cmds if _runnable(c)]
    assert len(runnable) == 2
    for argv in runnable:
        r = run(argv, cwd=tmp_path, env={"STUDIO_ENV": "test"})
        assert r.returncode == 0, f"{shlex.join(argv)}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"
