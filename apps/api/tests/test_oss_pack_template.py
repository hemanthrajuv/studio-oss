# SPDX-License-Identifier: AGPL-3.0-or-later
"""packs/_template: the content-pack checker validates it and its own tests pass (open-source-release 3.1)."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[3]
API = REPO / "apps" / "api"
TEMPLATE = REPO / "packs" / "_template"


def _packs(*args):
    env = {**os.environ, "STUDIO_ENV": "test"}
    return subprocess.run([sys.executable, "-m", "studio.packs", *args], cwd=API, env=env,
                          capture_output=True, text=True)


def test_template_validates_and_its_tests_pass():
    r = _packs("test", str(TEMPLATE))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok   _template: 2 entries, 4 test result(s)" in r.stdout


def test_template_is_never_installed():
    r = _packs("test", str(REPO / "packs"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "_template" not in r.stdout


def test_a_copy_renamed_as_the_guide_says_validates(tmp_path):
    dest = tmp_path / "packs" / "my-lights"
    shutil.copytree(TEMPLATE, dest)
    manifest = dest / "pack.yaml"
    manifest.write_text(manifest.read_text().replace("name: template", "name: my-lights"))
    r = _packs("test", str(dest))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok   my-lights" in r.stdout


def test_a_copy_that_breaks_a_rule_fails_naming_it(tmp_path):
    dest = tmp_path / "packs" / "my-lights"
    shutil.copytree(TEMPLATE, dest)
    (dest / "pack.yaml").write_text((dest / "pack.yaml").read_text().replace("name: template", "name: my-lights"))
    preset = dest / "entries" / "example-preset.yaml"
    preset.write_text(preset.read_text().replace("low warm sunlight", "low warm Arri SkyPanel sunlight"))
    r = _packs("test", str(dest))
    assert r.returncode == 1
    assert "example-golden-hour" in r.stdout and "no_brand_names" in r.stdout
