# SPDX-License-Identifier: AGPL-3.0-or-later
"""The contributor guide and security policy are reachable from the front door (open-source-release 3.2)."""
from __future__ import annotations

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[3]


def _links(md: str) -> set[str]:
    return set(re.findall(r"\]\(([^)#\s]+)", (REPO / md).read_text()))


def test_security_policy_is_linked_from_readme_and_contributing():
    assert "SECURITY.md" in _links("README.md")
    assert "SECURITY.md" in _links("CONTRIBUTING.md")
    assert "CONTRIBUTING.md" in _links("README.md")


def test_security_policy_has_a_private_channel_and_response_times():
    text = (REPO / "SECURITY.md").read_text()
    assert "Report a vulnerability" in text and "privately" in text
    for step in ("acknowledge", "confirm or reject", "critical or high-severity"):
        assert step in text


def test_contributing_covers_each_kind_of_change_and_sign_off():
    text = (REPO / "CONTRIBUTING.md").read_text()
    for part in ("**core**", "**provider plugin**", "**tool plugin**", "**content pack**", "packs/_template/",
                 "git commit -s", "Signed-off-by:", "make test"):
        assert part in text, part
