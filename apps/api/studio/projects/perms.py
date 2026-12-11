# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permissions this change adds to the people-and-roles table (design: "Permissions registered")."""
from __future__ import annotations

from studio.people.permissions import Role, register

_O, _P, _D, _A, _E, _R, _C = (Role.owner, Role.producer, Role.director, Role.artist, Role.editor,
                              Role.reviewer, Role.client)

TEMPLATES_MANAGE = register("templates.manage", (_O, _P), "Save, edit and delete house templates.")
STAGES_EDIT = register("stages.edit", (_O, _P), "Rename, add, reorder and remove a project's stages.")
GATES_APPROVE = register("gates.approve", (_O, _P, _D),
                         "Pass or reopen a gate (also needs to be the gate's approver or an owner).")
ACTIVITY_VIEW = register("activity.view", (_O, _P, _D, _A, _E, _R), "Read a project's activity log.")
