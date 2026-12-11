# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp: who may use the copilot (every role but client; guests never reach it)."""
from studio.people.permissions import TEAM, register

COPILOT_USE = register("copilot.use", TEAM, "Use the copilot: ask questions and confirm its proposed actions.")
