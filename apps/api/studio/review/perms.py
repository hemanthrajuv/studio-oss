# SPDX-License-Identifier: AGPL-3.0-or-later
"""What this change adds to people-and-roles' permission table (design: "Endpoints and permissions").

Reused, not registered here: `projects.view` (read a subject), `comments.create` (frame comments; clients
only on shared items), `tasks.edit` / `tasks.assign` (comment to task, from projects-and-board).
"""
from __future__ import annotations

from studio.people.permissions import PERMISSIONS, TEAM, Role, register

_O, _P, _D, _R = Role.owner, Role.producer, Role.director, Role.reviewer

_PERMS = (
    ("review.verdict", (_O, _P, _D, _R), "Approve or reject a keyframe or take version."),
    ("review.queue.view", TEAM, "See a project's review queue and flags."),
    ("review.gates.manage", (_O, _P), "Turn review gates on or off and name their approver."),
    ("review.clients.manage", (_O, _P), "Make client deliverables, send rounds and create or revoke review links."),
    ("review.autocheck.run", (_O, _P, _D, _R), "Run an automatic check by hand and change check settings."),
)
for _name, _roles, _desc in _PERMS:
    if _name not in PERMISSIONS:  # tests re-import modules; the table is process-wide
        register(_name, _roles, _desc)

VERDICT, QUEUE_VIEW, GATES_MANAGE, CLIENTS_MANAGE, AUTOCHECK_RUN = (p[0] for p in _PERMS)
PROJECTS_VIEW = "projects.view"
COMMENTS_CREATE = "comments.create"
TASKS_EDIT = "tasks.edit"
TASKS_ASSIGN = "tasks.assign"
