# SPDX-License-Identifier: AGPL-3.0-or-later
"""scripts/notices.py: licence allowlist and the generated THIRD_PARTY_NOTICES.md (open-source-release 2.4)."""
from __future__ import annotations

import importlib.util
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "notices.py"


def _load():
    spec = importlib.util.spec_from_file_location("notices", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["notices"] = mod
    spec.loader.exec_module(mod)
    return mod


nt = _load()
C = nt.Component


@pytest.mark.parametrize("expr, separate, ok", [
    ("MIT", False, True),
    ("Apache-2.0 OR BSD-3-Clause", False, True),
    ("BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0", False, True),
    ("BSD-2-Clause AND Apache-2.0 WITH LLVM-exception", False, True),
    ("LGPL-3.0-only", False, True),
    ("GPL-2.0-or-later", False, False),          # GPL only for a separate program
    ("GPL-2.0-or-later", True, True),
    ("SSPL-1.0", False, False),
    ("MIT AND SSPL-1.0", False, False),
    ("SSPL-1.0 OR MIT", False, True),
])
def test_allowlist(expr, separate, ok):
    assert nt.allowed(expr, separate) is ok


def test_disallowed_dependency_fails_naming_package_and_licence():
    comps = [C("Python (API)", "fastapi", "0.115", "MIT"),
             C("Python (API)", "evil-db-driver", "1.0", "SSPL-1.0"),
             C("Web server (Node)", "mystery", "2.0", "UNKNOWN"),
             C("Python (API)", "gpl-lib", "3.1", "GPL-3.0-only")]
    assert nt.problems(comps) == [
        "Python (API): evil-db-driver 1.0: licence SSPL-1.0 is not on the allowed list",
        "Web server (Node): mystery 2.0: licence unknown",
        "Python (API): gpl-lib 3.1: licence GPL-3.0-only is not on the allowed list (allowed only for separate programs)",
    ]


def test_check_mode_fails_on_a_disallowed_dependency(monkeypatch, capsys):
    fake = [C("Python (API)", "evil-db-driver", "1.0", "SSPL-1.0")]
    monkeypatch.setattr(nt, "collect", lambda: fake)
    monkeypatch.setattr(nt, "OUT", pathlib.Path("/nonexistent/notices.md"))
    assert nt.main(["--check"]) == 1
    assert "evil-db-driver 1.0: licence SSPL-1.0 is not on the allowed list" in capsys.readouterr().out


def test_ffmpeg_build_licence_comes_from_its_configure_flags(tmp_path, monkeypatch):
    f = tmp_path / "ff.txt"
    monkeypatch.setattr(nt, "FFMPEG_FILE", f)
    f.write_text("ffmpeg version 7.1\nconfiguration: --enable-gpl --enable-libx264\n")
    c = nt.ffmpeg_component()
    assert (c.licence, c.separate, c.version) == ("GPL-2.0-or-later", True, "7.1")
    f.write_text("ffmpeg version 7.1\nconfiguration: --enable-gpl --enable-version3\n")
    assert nt.ffmpeg_component().licence == "GPL-3.0-or-later"
    f.write_text("ffmpeg version 7.1\nconfiguration: --enable-shared\n")
    assert nt.ffmpeg_component().licence == "LGPL-2.1-or-later"
    f.write_text("ffmpeg version 7.1\nconfiguration: --enable-gpl --enable-nonfree\n")
    assert nt.problems([nt.ffmpeg_component()])  # nonfree cannot be redistributed


@pytest.mark.skipif(shutil.which("pnpm") is None or not (REPO / "apps/web/node_modules").exists(),
                    reason="needs pnpm and apps/web/node_modules")
def test_committed_notices_match_a_regeneration():
    r = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stdout[-3000:]
    text = (REPO / "THIRD_PARTY_NOTICES.md").read_text()
    for must in ("| ffmpeg |", "| opentimelineio |", "| Blender |", "| HyperFrames |",
                 "apps/web/public/dev/review/take-a.webm", "## Provider plugins" if "Provider plugins" in text else ""):
        assert must in text
