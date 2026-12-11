# SPDX-License-Identifier: AGPL-3.0-or-later
"""studio doctor (open-source-release 6.4): an install is told what to change before upgrading."""
from __future__ import annotations

import pathlib

import pytest

from studio import doctor
from studio.ops import settings_check

REPO = pathlib.Path(__file__).resolve().parents[3]
GOOD = ("STUDIO_SECRET_KEY=k\nSTUDIO_DATABASE_URL=postgresql+psycopg://s:p@db/studio\nSTUDIO_APP_DB_PASSWORD=p\n"
        "STUDIO_APP_ORIGIN=https://studio.example.org\n")


@pytest.fixture
def next_release(monkeypatch):
    """A release after this one that makes a new setting required."""
    m = settings_check.manifest()
    future = {"releases": [*m["releases"], {"version": "9.0.0", "notes": "UPGRADING.md#900",
                                            "required": [{"name": "STUDIO_NEW_THING", "help": "the new thing"}]}]}
    monkeypatch.setattr(settings_check, "manifest", lambda: future)


def _env(tmp_path, text):
    p = tmp_path / ".env.prod"
    p.write_text(text)
    return p


def test_new_required_setting_is_named_with_its_upgrade_note(tmp_path, capsys, next_release):
    code = doctor.main(["--env", str(_env(tmp_path, GOOD)), "--offline"])
    out = capsys.readouterr().out
    assert code == 1
    assert "missing setting STUDIO_NEW_THING: the new thing (required since 9.0.0; see UPGRADING.md#900)" in out
    assert "STUDIO_SECRET_KEY" not in out  # only what must change


def test_a_complete_env_has_nothing_to_fix(tmp_path, capsys):
    assert doctor.main(["--env", str(_env(tmp_path, GOOD)), "--offline"]) == 0
    assert "nothing to fix" in capsys.readouterr().out


def test_checks_the_file_not_the_process(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("STUDIO_SECRET_KEY", "from-the-process")
    text = GOOD.replace("STUDIO_SECRET_KEY=k\n", "STUDIO_SECRET_KEY=\n")
    assert doctor.main(["--env", str(_env(tmp_path, text)), "--offline"]) == 1
    assert "missing setting STUDIO_SECRET_KEY" in capsys.readouterr().out


def test_every_release_note_anchor_exists():
    text = (REPO / "UPGRADING.md").read_text()
    for rel in settings_check.manifest()["releases"]:
        anchor = rel["notes"].split("#", 1)[1]
        heading = "## " + rel["version"]
        assert heading in text and anchor == rel["version"].replace(".", ""), rel


def test_live_checks_list_pending_migrations(person, capsys, monkeypatch, tmp_path):
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from studio.ops import schema
    script = ScriptDirectory.from_config(Config(str(schema.ALEMBIC_INI)))
    head = schema.heads()[0]
    parent = script.get_revision(head).down_revision  # the database one migration behind
    monkeypatch.setattr(schema, "current", lambda: (parent,))
    assert doctor.main(["--env", str(_env(tmp_path, GOOD))]) == 0  # pending migrations are a note, not a fix
    out = capsys.readouterr().out
    assert "database reachable" in out and "will run 1 migration(s)" in out and f"  {head} " in out
    assert "object store: ok" in out
