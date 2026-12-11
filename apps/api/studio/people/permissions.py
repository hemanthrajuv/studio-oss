# SPDX-License-Identifier: AGPL-3.0-or-later
"""The seven roles and the one permission table every protected action is decided by.

Features never compare roles: they name a permission in `require(...)` and add their own permissions
to the table with `register()` at import time. A name registered twice fails at start.
"""
from __future__ import annotations

import contextvars
import enum
from collections.abc import Callable, Iterable


class Role(enum.StrEnum):
    owner = "owner"
    producer = "producer"
    director = "director"
    artist = "artist"
    editor = "editor"
    reviewer = "reviewer"
    client = "client"


ROLES: tuple[Role, ...] = tuple(Role)

PERMISSIONS: dict[str, frozenset[Role]] = {}
DESCRIPTIONS: dict[str, str] = {}


class DuplicatePermission(ValueError):
    pass


def register(name: str, roles: Iterable[Role | str], description: str) -> str:
    """Add a permission to the table. Returns the name, so modules can keep it as a constant."""
    if name in PERMISSIONS:
        raise DuplicatePermission(f"permission {name!r} is already registered")
    PERMISSIONS[name] = frozenset(Role(r) for r in roles)
    DESCRIPTIONS[name] = description
    return name


# The grants of the request being served: {"scopes": frozenset | None}. A request made with an API token
# fills in its scopes (studio.tokens.bearer); allows() then also needs the token to cover the permission,
# so a direct allows() call can never give a token more than its scopes (copilot-and-mcp). None outside a
# request (jobs, scripts): the role alone decides.
REQUEST_GRANTS: contextvars.ContextVar[dict | None] = contextvars.ContextVar("request_grants", default=None)
_token_covers: Callable[[frozenset[str], str], bool] = lambda scopes, permission: False  # default deny


def set_token_check(check: Callable[[frozenset[str], str], bool]) -> None:
    """Install how token scopes cover permissions (studio.tokens.scopes); until then tokens get nothing."""
    global _token_covers
    _token_covers = check


def token_scopes() -> frozenset[str] | None:
    grants = REQUEST_GRANTS.get()
    return None if grants is None else grants.get("scopes")


def holds(role: Role | str | None, permission: str) -> bool:
    """Whether `role` holds `permission`, ignoring any token scopes. For require(), which names the missing
    scope itself, and for questions about other people's roles; features call allows()."""
    if permission not in PERMISSIONS:
        raise KeyError(f"permission {permission!r} is not registered")
    return role is not None and Role(role) in PERMISSIONS[permission]


def allows(role: Role | str | None, permission: str) -> bool:
    """Whether `role` holds `permission` (and, in a request made with an API token, whether the token's scopes
    cover it). An unregistered permission is a programming error."""
    if not holds(role, permission):
        return False
    scopes = token_scopes()
    return scopes is None or _token_covers(scopes, permission)


def permissions_of(role: Role | str | None) -> list[str]:
    """Every permission `role` holds, sorted by name."""
    if role is None:
        return []
    r = Role(role)
    return sorted(name for name, roles in PERMISSIONS.items() if r in roles)


O, P, D, A, E, R, C = ROLES
EVERYONE = ROLES
TEAM = (O, P, D, A, E, R)  # every role but client
MAKERS = (O, P, D, A, E)
LEADS = (O, P, D)
MANAGERS = (O, P)

# The initial table (design.md, "Permission table"). Client rows marked ¹ there apply only on projects
# the client holds a role on and only to shared items; that narrowing is done by project resolution and
# the share check, not here.
register("workspace.manage", (O,), "Rename or delete the workspace.")
register("members.view", TEAM, "See who is in the workspace.")
register("members.manage", MANAGERS, "Invite people, change roles and remove members (never owners).")
register("members.manage_owners", (O,), "Make or unmake an owner.")
register("projects.view", EVERYONE, "See projects (clients: only their projects).")
register("projects.create", LEADS, "Create projects.")
register("projects.edit", LEADS, "Change a project's title and settings.")
register("projects.delete", MANAGERS, "Delete projects.")
register("content.edit", MAKERS, "Write and revise work items.")
register("content.approve", LEADS, "Approve versions and gates.")
register("generation.run", MAKERS, "Start paid or GPU work.")
register("comments.create", EVERYONE, "Comment (clients: only on shared items).")
register("shares.manage", MANAGERS, "Share items with guests and revoke shares.")
register("spend.view_all", MANAGERS, "See everyone's spend.")
register("spend.view_own", TEAM, "See one's own usage.")


def limited_to_own_projects(role: Role | str | None) -> bool:
    """Whether a workspace role sees only the projects it holds a project role on (clients)."""
    return role is not None and Role(role) == Role.client


def role_matches(role: Role | str | None, *wanted: Role | str) -> bool:
    """Whether `role` is one of `wanted`. Only for rules where a role is named as data (e.g. a stage's
    approver role); everything else checks a permission with `allows()` or `require()`."""
    return role is not None and Role(role) in {Role(w) for w in wanted}
