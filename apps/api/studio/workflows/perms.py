# SPDX-License-Identifier: AGPL-3.0-or-later
"""What workflows add to people-and-roles' permission table (design: "Endpoints")."""
from __future__ import annotations

from studio.people.permissions import PERMISSIONS, Role, register

_O, _P, _D = Role.owner, Role.producer, Role.director

_PERMS = (
    ("workflows.manage", (_O, _P), "Create, edit, clone, draft and archive workflow templates; pause, resume "
                                   "or cancel anyone's workflow run."),
    ("workflows.run", (_O, _P, _D), "See workflow templates and start workflow runs on a project."),
)
for _name, _roles, _desc in _PERMS:
    if _name not in PERMISSIONS:  # tests re-import modules; the table is process-wide
        register(_name, _roles, _desc)

WORKFLOWS_MANAGE, WORKFLOWS_RUN = (p[0] for p in _PERMS)
