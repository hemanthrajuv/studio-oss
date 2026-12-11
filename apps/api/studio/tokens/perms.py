# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp permissions for tokens and agent call records (design: "Endpoints and permissions")."""
from studio.people.permissions import TEAM, Role, register

TOKENS_MANAGE = register("tokens.manage", TEAM, "Create, list and revoke one's own API tokens.")
TOKENS_ADMIN = register("tokens.admin", (Role.owner,), "See and revoke every member's API tokens.")
AGENT_CALLS_VIEW_ALL = register("agent.calls.view_all", (Role.owner,),
                                "See every member's copilot and MCP calls (others see their own).")
