# SPDX-License-Identifier: AGPL-3.0-or-later
"""The workflow job kinds (listed once in studio.jobs.registry.HANDLER_MODULES): `workflow.step` (and its
`gen` pool twin), `workflow.advance`, `workflow.judge` and `workflow.draft_template`."""
from studio.workflows import steps  # noqa: F401
from studio.workflows import draft  # noqa: F401,E402
from studio.workflows import judge, runner  # noqa: F401,E402
