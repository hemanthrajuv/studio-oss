# SPDX-License-Identifier: AGPL-3.0-or-later
"""Request dependencies: the database transaction, the signed-in person, and the active company.

Every request that touches tenant data runs in one transaction as `studio_app` that starts with
`SET LOCAL app.company_id` (via set_company), so row-level security limits every query to the
active company even when the query itself forgets to filter.
"""
from __future__ import annotations

import dataclasses
import hmac
import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.auth import sessions
from studio.config import get_settings
from studio.db import app_session, set_company
from studio.db.models import Membership, Project, ProjectMember, Session, User
from studio.people.permissions import holds, limited_to_own_projects

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_db() -> Iterator[DB]:
    """One transaction per request, as the app role; committed before the response is sent."""
    with app_session() as db, db.begin():
        yield db


DBDep = Annotated[DB, Depends(get_db, scope="function")]


@dataclasses.dataclass
class Auth:
    """The principal of a request: who is acting, in which workspace, with which role.

    Sessions produce it now (via="session"); API tokens will produce it later with scopes that can
    only narrow what the role allows. `role` is the workspace role, read from the database on every
    request. `permission` is the permission the route's `require()` named; `project_role` is the
    effective role on the last project resolved by `load_project`.
    """

    user: User
    session: Session | None
    company_id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None
    role: str | None = None
    via: str = "session"
    permission: str | None = None
    project_id: uuid.UUID | None = None
    project_role: str | None = None
    # API tokens (copilot-and-mcp): set when via="token"; scopes narrow the role, a bound project is the
    # only one the token reaches. `agent` is copilot or mcp when a signed X-Studio-Agent header came along.
    token_id: uuid.UUID | None = None
    scopes: frozenset[str] = frozenset()
    token_project_id: uuid.UUID | None = None
    token_name: str | None = None
    agent: str | None = None
    agent_ref: str | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def workspace_role(self) -> str | None:
        return self.role


Principal = Auth


def user_companies(db: DB, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(func.user_companies(user_id))))


def first_workspace(db: DB, user_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID, str] | None:
    """(company, org, role) of the person's oldest membership, or None. Leaves that company set."""
    for company_id in user_companies(db, user_id):
        set_company(db, company_id)
        m = db.scalar(select(Membership).where(Membership.user_id == user_id)
                      .order_by(Membership.created_at).limit(1))
        if m:
            return m.company_id, m.org_id, m.role
    set_company(db, None)
    return None


def membership(db: DB, user_id: uuid.UUID, org_id: uuid.UUID) -> Membership | None:
    """The membership in an org of the company currently set (row-level security applies)."""
    return db.get(Membership, (org_id, user_id))


def current_auth(request: Request, response: Response, db: DBDep) -> Auth:
    """The signed-in person (session cookie) or the owner of an API token (Authorization: Bearer,
    studio.tokens.bearer), with the active company set for this transaction. 401 if none."""
    from studio.tokens import bearer
    if bearer.bearer_value(request) is not None:
        return bearer.authenticate(request, db)
    auth = _session_auth(request, response, db)
    bearer.apply_agent(request, auth)
    return auth


def _session_auth(request: Request, response: Response, db: DB) -> Auth:
    """The signed-in person, with their active company set for this transaction. 401 if none.

    Unsafe methods must carry the session's CSRF token in X-CSRF-Token (the middleware has already
    refused a foreign Origin and a missing header; here the value is checked).
    """
    token = request.cookies.get(sessions.COOKIE)
    sess = sessions.lookup(db, token)
    if sess is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "You are not signed in.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), sess.csrf_token.encode()):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing or invalid CSRF token.")
    user = db.get(User, sess.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "You are not signed in.")
    if getattr(sess, "touched", False):
        set_cookie(response, token)  # keeps the cookie's lifetime in step with the sliding expiry

    auth = Auth(user=user, session=sess)
    if sess.active_company_id and sess.active_org_id:
        set_company(db, sess.active_company_id)
        m = membership(db, user.id, sess.active_org_id)
        if m:
            auth.company_id, auth.org_id, auth.role = m.company_id, m.org_id, m.role
            return auth
    # No (longer a) member of the remembered org: fall back to the oldest membership.
    ws = first_workspace(db, user.id)
    if ws:
        auth.company_id, auth.org_id, auth.role = ws
        sessions.set_active(db, sess.id, ws[0], ws[1])
    return auth


AuthDep = Annotated[Auth, Depends(current_auth)]


class Forbidden(HTTPException):
    """403 naming the permission the person lacks; the app's handler adds `error` and `permission`
    next to the usual `detail` message."""

    def __init__(self, permission: str):
        super().__init__(status.HTTP_403_FORBIDDEN,
                         f"You don't have permission to do this ({permission}).")
        self.permission = permission


def not_found(what: str = "Not found.") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, what)


def require(permission: str, project_param: str | None = "project_id", project_from_item: bool = False):
    """Dependency that allows the request only when the person's effective role holds `permission`.

    - When the route path has `{project_param}`, the effective role is the person's role on that
      project when they have one, else their workspace role. A workspace client with no role on the
      project gets 404, as does anyone outside the project's organisation, so existence is not revealed.
    - Otherwise the workspace role decides. With `project_from_item=True` (routes addressed by an item
      id, such as /jobs/{id}/cancel) a project role that grants the permission also lets the request
      through, and the route must call `load_project` for the item's project, which decides.
    - Missing permission: 403 naming it. Roles are read from the database on every request.
    """

    def check(request: Request, auth: AuthDep, db: DBDep) -> Auth:
        auth.permission = permission
        raw = request.path_params.get(project_param) if project_param else None
        if raw is not None:
            try:
                project_id = uuid.UUID(str(raw))
            except ValueError:
                raise not_found("Project not found.") from None
            load_project(db, auth, project_id)
            return _narrowed(auth, permission)
        if holds(auth.role, permission):
            return _narrowed(auth, permission)
        if project_from_item and auth.org_id and _project_roles_grant(db, auth, permission):
            return _narrowed(auth, permission)
        raise Forbidden(permission)

    check.__name__ = f"require_{permission.replace('.', '_')}"
    check.permission = permission  # type: ignore[attr-defined]  # read by the route-walking tests
    return check


def _narrowed(auth: Auth, permission: str) -> Auth:
    """A token request also needs the permission's scope (studio.tokens.scopes; 403 naming it)."""
    if auth.token_id is not None:
        from studio.tokens import scopes
        scopes.check(auth, permission)
    return auth


def _project_roles_grant(db: DB, auth: Auth, permission: str) -> bool:
    roles = db.scalars(select(ProjectMember.role).join(Project, Project.id == ProjectMember.project_id)
                       .where(ProjectMember.user_id == auth.user.id, Project.org_id == auth.org_id)).all()
    return any(holds(r, permission) for r in roles)


def project_access(db: DB, auth: Auth, project_id: uuid.UUID) -> tuple[Project, str] | None:
    """The project and the person's effective role on it, with the transaction switched to the
    project's company if it is another of theirs; None when they may not see it."""
    companies = [auth.company_id] + [c for c in user_companies(db, auth.user.id) if c != auth.company_id]
    if auth.token_id is not None:
        companies = [auth.company_id]  # a token reaches only its own workspace
    for company_id in companies:
        if company_id is None:
            continue
        set_company(db, company_id)
        project = db.get(Project, project_id)
        if project is None:
            continue
        m = membership(db, auth.user.id, project.org_id)
        if m is None:
            break
        pm = db.get(ProjectMember, (project.id, auth.user.id))
        if pm is not None:
            role = pm.role
        elif limited_to_own_projects(m.role):
            break  # clients see only the projects they were added to
        else:
            role = m.role
        if company_id != auth.company_id:
            auth.company_id = company_id
        return project, role
    set_company(db, auth.company_id)
    return None


def load_project(db: DB, auth: Auth, project_id: uuid.UUID) -> Project:
    """A project the person may see, switching the transaction to its company if it is another of
    theirs. Anything else is 404, exactly as if it did not exist. When the route named a permission,
    the effective role on this project must hold it (403 otherwise)."""
    found = None if auth.token_project_id not in (None, project_id) else project_access(db, auth, project_id)
    if found is None:
        raise not_found("Project not found.")
    project, role = found
    auth.project_id, auth.project_role = project.id, role
    if auth.permission is not None and not holds(role, auth.permission):
        raise Forbidden(auth.permission)
    if auth.permission is not None:
        _narrowed(auth, auth.permission)
    return project


def set_cookie(response: Response, token: str | None) -> None:
    if not token:
        return
    s = get_settings()
    response.set_cookie(sessions.COOKIE, token, max_age=int(sessions.lifetime().total_seconds()),
                        httponly=True, samesite="lax", secure=s.secure_cookies, path="/")


def clear_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(sessions.COOKIE, httponly=True, samesite="lax", secure=s.secure_cookies, path="/")
