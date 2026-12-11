# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 8.2: the policy snippet in docs/technical.md "Adding an agent" is a real entry."""
import re

from studio.agent import policy
from studio.config import REPO_ROOT


def test_the_documented_policy_entry_matches_the_registry():
    doc = (REPO_ROOT / "docs" / "technical.md").read_text()
    section = doc[doc.index("## Adding an agent"):]
    code = re.search(r"```python\n(.*?)```", section, re.S).group(1)
    snippet = "\n".join(line.strip() for line in code.strip().splitlines()).rstrip(",")
    entry = eval(snippet, {"_job": policy._job})  # noqa: S307 - our own doc, checked against our own registry
    assert entry == policy.POLICIES[entry.name]
