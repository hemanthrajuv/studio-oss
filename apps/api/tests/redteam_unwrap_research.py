# SPDX-License-Identifier: AGPL-3.0-or-later
"""pytest plugin for test_redteam_run (`-p redteam_unwrap_research`): research's card and steer go to the
model as plain tagged text instead of `Untrusted` parts, i.e. untrusted wrapping in research is disabled.
Only ever loaded into the red-team run's child pytest by that test."""
from studio.references import briefs


def _plain(name: str, text: str) -> str:
    return f"<{name}>\n{text or ''}\n</{name}>"


briefs.untrusted_block = _plain
