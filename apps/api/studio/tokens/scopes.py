# SPDX-License-Identifier: AGPL-3.0-or-later
"""Token scopes: what a token may do on top of its owner's role (design: "API tokens").

    require(permission) for a token principal: the owner's current role must hold the permission (as for
    a browser), then the permission's scope must be among the token's scopes. Default deny: a permission
    that is not mapped here is refused to every token, and a route that names no permission at all is
    refused to tokens unless it is marked `token_open` (studio.tokens.bearer).

tests/test_tokens_scopes.py walks the permission registry and fails for any permission that is neither in
SCOPE_OF nor in TOKEN_DENIED, so a new permission cannot reach tokens by accident.
"""
from __future__ import annotations

from typing import Any

from studio.projects.errors import ApiError

SCOPES = ("read", "write", "generate", "review")

SCOPE_OF: dict[str, str] = {
    # read: seeing things
    "projects.view": "read", "activity.view": "read", "budget.view": "read", "learning.view": "read",
    "traces.view": "read", "review.queue.view": "read", "members.view": "read", "spend.view_own": "read",
    # write: creating and changing work
    "content.edit": "write", "projects.create": "write", "projects.edit": "write", "tasks.edit": "write",
    "tasks.assign": "write", "comments.create": "write", "audio.edit": "write", "takes.edit": "write",
    "timeline.edit": "write", "prompts.edit": "write", "delivery.manage": "write",
    # generate: anything that costs money or GPU time
    "generation.run": "generate", "generation.spend": "generate", "evals.run": "generate",
    "review.autocheck.run": "generate",
    # review: decisions on other people's work
    "review.verdict": "review", "content.approve": "review", "gates.approve": "review", "takes.choose": "review",
}

# Never through a token, whatever its scopes: administration, sharing, money settings, keys, the
# copilot and the token management itself.
TOKEN_DENIED: frozenset[str] = frozenset({
    "workspace.manage", "members.manage", "members.manage_owners", "shares.manage", "spend.view_all",
    "projects.delete", "budget.edit", "stages.edit", "templates.manage", "jobs.manage", "library.manage",
    "models.manage", "providers.manage", "prompts.promote", "evals.manage", "review.clients.manage",
    "review.gates.manage", "delivery.presets", "agents.manage", "agents.audit.view",
    "copilot.use", "tokens.manage", "tokens.admin", "agent.calls.view_all",
    # Human judgements that calibrate judges and rank models: a token's vote or label would pollute them.
    "arena.vote", "evals.label",
    # Arena pools and workflows: managing them, or starting runs that spend, has no token use case yet.
    "arena.manage", "workflows.manage", "workflows.run",
})


def covers(scopes: frozenset[str], permission: str) -> bool:
    """Whether a token with `scopes` may use `permission` (default deny: unmapped or denied → False)."""
    scope = SCOPE_OF.get(permission)
    return scope is not None and permission not in TOKEN_DENIED and scope in scopes


def scope_of(permission: str) -> str | None:
    return SCOPE_OF.get(permission)


def check(auth: Any, permission: str) -> None:
    """Refuse a token request whose token may not use `permission` (403 naming the scope)."""
    scope = SCOPE_OF.get(permission)
    if scope is None:
        raise ApiError(403, "token_denied", f"API tokens can't do this ({permission}). Use the app.",
                       permission=permission)
    if scope not in (auth.scopes or ()):
        raise ApiError(403, "missing_scope",
                       f"This token doesn't have the {scope} scope needed for this ({permission}).",
                       scope=scope, permission=permission)


def _install() -> None:
    from studio.people import permissions
    permissions.set_token_check(covers)


_install()
