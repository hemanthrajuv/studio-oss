# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 8.2: docs/mcp.md's snippets have the shape the settings page generates."""
import json
import pathlib
import re

from tokenhelpers import issue

DOC = pathlib.Path(__file__).resolve().parents[3] / "docs" / "mcp.md"


def test_documented_commands_match_the_generated_snippets(person):
    doc = DOC.read_text()
    made = issue(person)
    url, value = made["snippets"]["mcp_url"], made["value"]
    documented = re.search(r"```sh\n(claude mcp add .*?)\n```", doc, re.S).group(1).strip()
    generic = documented.replace("https://studio.example.com/api/mcp", url).replace("stu_…", value)
    assert generic == made["snippets"]["claude_code"]
    block = re.search(r"```json\n(.*?)\n```", doc, re.S).group(1)
    assert json.loads(block.replace("https://studio.example.com/api/mcp", url).replace("stu_…", value)) \
        == json.loads(made["snippets"]["claude_desktop"])
    for tool in ("approve_quote", "generate_keyframes", "review_verdict", "create_project"):
        assert f"`{tool}`" in doc
