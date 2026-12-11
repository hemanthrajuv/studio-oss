# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sign up, sign in, sign out, and who am I."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from studio.auth import passwords, sessions
from studio.db import app_session
from studio.db.models import LoginAttempt, User
from studio.deps import (Auth, AuthDep, DBDep, clear_cookie, first_workspace, set_cookie)
from studio.schemas import Me, OrgOut, SignIn, SignUp, UserOut, WorkspaceOut
from studio.tenancy.service import create_workspace, list_orgs

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SIGNIN_FAILED = "Email or password is incorrect."
MAX_FAILURES = 10
WINDOW = dt.timedelta(minutes=15)


def active_workspace(db: DB, auth: Auth, orgs: list[dict]) -> WorkspaceOut | None:
    from studio.people.team import team_mode

    org = next((o for o in orgs if o["id"] == auth.org_id), None)
    if org is None:
        return None
    return WorkspaceOut(org_id=org["id"], company_id=org["company_id"], name=org["company_name"], role=org["role"],
                        team=team_mode(db, org["id"]))


def me(db: DB, auth: Auth) -> Me:
    orgs = list_orgs(db, auth.user.id, restore=auth.company_id)
    return Me(
        user=UserOut.model_validate(auth.user),
        orgs=[OrgOut(**{k: o[k] for k in ("id", "name", "company_id", "company_name", "role")},
                     active=o["id"] == auth.org_id) for o in orgs],
        active_org_id=auth.org_id,
        workspace=active_workspace(db, auth, orgs),
        csrf_token=auth.session.csrf_token,
    )


def _start_session(db: DB, request: Request, response: Response, user: User) -> Me:
    # A sign-in replaces whatever session this browser had (no session fixation).
    old = sessions.lookup(db, request.cookies.get(sessions.COOKIE))
    if old is not None:
        sessions.revoke(db, old.id)
    ws = first_workspace(db, user.id)
    company_id, org_id, role = ws if ws else (None, None, None)
    token, sess = sessions.create(db, user.id, company_id, org_id)
    set_cookie(response, token)
    return me(db, Auth(user=user, session=sess, company_id=company_id, org_id=org_id, role=role))


@router.post("/signup", status_code=status.HTTP_201_CREATED, response_model=Me)
def signup(body: SignUp, request: Request, response: Response, db: DBDep) -> Me:
    """Create an account and a personal workspace (a company with one organisation), and sign in."""
    email, name = body.email.strip(), body.name.strip()
    if not EMAIL.match(email):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter a valid email address.")
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter your name.")
    if len(body.password) < passwords.MIN_LENGTH:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Use a password of at least {passwords.MIN_LENGTH} characters.")
    taken = HTTPException(status.HTTP_409_CONFLICT,
                          "An account can't be created with this email. Try signing in instead.")
    if db.scalar(select(User.id).where(User.email == email)):
        raise taken
    user = User(email=email, name=name, password_hash=passwords.hash_password(body.password))
    db.add(user)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:  # signed up at the same moment from elsewhere
        raise taken from None
    create_workspace(db, user, company_name=f"{name}'s studio")
    out = _start_session(db, request, response, user)
    return out


@router.post("/signin", response_model=Me)
def signin(body: SignIn, request: Request, response: Response, db: DBDep) -> Me:
    """Sign in. Unknown email and wrong password give the same answer; more than 10 failures for
    one email within 15 minutes lock that email until the window passes."""
    email = body.email.strip()
    since = dt.datetime.now(dt.UTC) - WINDOW
    failures = db.scalar(select(func.count()).select_from(LoginAttempt)
                         .where(LoginAttempt.email == email, LoginAttempt.at > since))
    if failures >= MAX_FAILURES:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "Too many attempts to sign in. Try again in 15 minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if not passwords.verify_password(user.password_hash if user else None, body.password):
        with app_session() as other, other.begin():  # kept even though this request fails
            other.add(LoginAttempt(email=email))
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SIGNIN_FAILED)
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(body.password)
    db.execute(delete(LoginAttempt).where(LoginAttempt.email == email))
    return _start_session(db, request, response, user)


@router.post("/signout", status_code=status.HTTP_204_NO_CONTENT)
def signout(auth: AuthDep, db: DBDep, response: Response) -> None:
    """End this session; other sessions keep working."""
    sessions.revoke(db, auth.session.id)
    clear_cookie(response)


@router.post("/signout-all", status_code=status.HTTP_204_NO_CONTENT)
def signout_all(auth: AuthDep, db: DBDep, response: Response) -> None:
    """End every session of this account, this one included."""
    sessions.revoke_all(db, auth.user.id)
    clear_cookie(response)


@router.get("/me", response_model=Me)
def get_me(auth: AuthDep, db: DBDep) -> Me:
    """The signed-in person, their organisations, and the CSRF token for unsafe requests."""
    return me(db, auth)
