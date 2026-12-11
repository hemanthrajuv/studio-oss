# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.1: the register, and the CLI refusing unchecked entries."""
from __future__ import annotations

import datetime as dt

import pytest

from bench import __main__ as cli
from bench import register
from bench.tests.conftest import TINY_REGISTER


def test_shipped_register_geneval_checked_and_arcface_dropped():
    entries = register.load()
    assert {"geneval", "arcface-cast-set"} <= set(entries)
    for e in entries.values():
        assert e.version and e.licence and e.scorer and e.source_url.startswith("https://")
    g = entries["geneval"]
    assert g.checked and g.checked_by.strip()
    dt.date.fromisoformat(g.checked_on)                                       # a real date
    assert "af4902f24d3ca90ebbb446dd9891a59e0f82725f" in g.version             # pinned commit
    a = entries["arcface-cast-set"]
    assert not a.checked                                                      # dropped: the CLI refuses it
    assert "non-commercial" in a.licence and "non-commercial" in a.extra["dropped"]
    with pytest.raises(register.Unchecked):
        register.require("arcface-cast-set")


def test_unchecked_entry_is_refused():
    with pytest.raises(register.Unchecked, match="verify its name, version and licence"):
        register.require("unchecked", TINY_REGISTER)


def test_missing_entry_and_missing_fields(tmp_path):
    with pytest.raises(register.RegisterError, match="not in the benchmark register"):
        register.require("nope", TINY_REGISTER)
    bad = tmp_path / "register.yaml"
    bad.write_text("benchmarks:\n  x:\n    name: X\n    version: '1'\n")
    with pytest.raises(register.RegisterError, match="lacks source_url, licence, scorer"):
        register.load(bad)


def test_cli_refuses_unchecked_before_anything_runs(tmp_path, generations, judge):
    said: list[str] = []
    code = cli.main(["--register", str(TINY_REGISTER), "run", "unchecked", "--model", "mock:image", "--yes",
                     "--out", str(tmp_path / "out"), "--docs", str(tmp_path / "index.md")], llm=judge, out=said.append)
    assert code == 2
    assert said[0].startswith("Not run:") and "not checked" in said[0]
    assert generations == [] and judge.calls == []
    assert not (tmp_path / "out").exists() and not (tmp_path / "index.md").exists()


def test_cli_refuses_the_dropped_arcface_entry(tmp_path, generations, judge):
    said: list[str] = []
    code = cli.main(["run", "arcface-cast-set", "--model", "mock:image", "--yes", "--out", str(tmp_path / "o")],
                    llm=judge, out=said.append)
    assert code == 2 and "not checked" in said[0]
    assert generations == [] and not (tmp_path / "o").exists()


def test_cli_refuses_a_checked_entry_without_an_adapter(tmp_path, generations, judge):
    reg = tmp_path / "register.yaml"
    reg.write_text("benchmarks:\n  x:\n    name: X\n    version: '1'\n    source_url: https://example.org\n"
                   "    licence: MIT\n    scorer: s\n    checked_on: '2026-12-11'\n    checked_by: t\n")
    said: list[str] = []
    code = cli.main(["--register", str(reg), "run", "x", "--model", "mock:image", "--yes",
                     "--out", str(tmp_path / "o")], llm=judge, out=said.append)
    assert code == 2 and "no harness adapter" in said[0]
    assert generations == []
