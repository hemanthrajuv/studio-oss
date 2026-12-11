# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security permissions (design: "Endpoints and permissions")."""
from studio.people.permissions import Role, register

AGENTS_MANAGE = register("agents.manage", (Role.owner,),
                         "Pause and resume agents, change agent limits and research domains.")
AGENTS_AUDIT_VIEW = register("agents.audit.view", (Role.owner, Role.producer),
                             "See agent policies, switches, limits and the agent audit log.")
