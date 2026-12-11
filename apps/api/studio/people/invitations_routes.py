# SPDX-License-Identifier: AGPL-3.0-or-later
"""Invitation routes: create, list and revoke (members.manage); preview and accept by token."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from studio.auth import sessions
from studio.deps import Auth, AuthDep, DBDep, Forbidden, require
from studio.people import invitations as inv
from studio.people.permissions import Role, allows
from studio.schemas import Role as RoleName

router = APIRouter(tags=["people"])

Manager = Annotated[Auth, Depends(require("members.manage"))]

State = Literal["pending", "expired", "revoked", "used_up"]


class InvitationCreate(BaseModel):
    kind: Literal["email", "link"]
    role: RoleName
    email: str | None = Field(default=None, max_length=320, description="Required for kind=email.")
    project_id: uuid.UUID | None = Field(default=None, description="Also give this role on one project.")
    expires_in_days: int = Field(default=inv.DEFAULT_DAYS, ge=1, le=90)
    expires_at: dt.datetime | None = Field(default=None, description="Instead of expires_in_days: when it ends "
                                           "(within 90 days).")
    max_uses: int = Field(default=1, ge=1, le=1000, description="Link invitations only; email ones are single-use.")


class InvitationOut(BaseModel):
    id: uuid.UUID
    kind: Literal["email", "link"]
    email: str | None
    role: RoleName
    project_id: uuid.UUID | None
    max_uses: int
    uses: int
    expires_at: dt.datetime
    revoked_at: dt.datetime | None
    created_at: dt.datetime
    created_by: uuid.UUID | None
    state: State
    link: str | None = Field(description="The accept link (pending invitations only).")


class InvitationCreated(InvitationOut):
    mail_job_id: uuid.UUID | None = Field(description="The mail.send job of an email invitation.")


class InvitationPreview(BaseModel):
    state: State
    valid: bool = Field(description="Whether it can be accepted now (state is pending).")
    reason: Literal["expired", "revoked", "used_up"] | None = Field(description="Why not, when not valid.")
    workspace_name: str
    org_name: str
    role: RoleName
    project_title: str | None
    invited_by: str | None
    kind: Literal["email", "link"]
    email: str | None = Field(description="The address an email invitation is bound to.")
    expires_at: dt.datetime


class InvitationAccepted(BaseModel):
    company_id: uuid.UUID
    org_id: uuid.UUID
    role: RoleName
    project_id: uuid.UUID | None
    joined: bool = Field(description="False when the person was already a member; nothing changed.")


def _out(i: inv.Invitation, cls=InvitationOut, **extra) -> InvitationOut:
    state = inv.state_of(i)
    return cls(id=i.id, kind=i.kind, email=i.email, role=i.role, project_id=i.project_id, max_uses=i.max_uses,
               uses=i.uses, expires_at=i.expires_at, revoked_at=i.revoked_at, created_at=i.created_at,
               created_by=i.created_by, state=state,
               link=inv.url_for(inv.token_for(i.id)) if state == "pending" else None, **extra)


def _refused(e: inv.InvitationError) -> JSONResponse:
    return JSONResponse({"detail": e.message, "error": e.code}, status_code=e.status)


ERRORS = {404: {"description": "Unknown invitation"}, 410: {"description": "Expired, revoked or used up"}}


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(auth: Manager, db: DBDep, include_ended: bool = False) -> list[InvitationOut]:
    """Invitations of the active workspace, newest first; pending ones only unless include_ended."""
    return [_out(i) for i in inv.list_for(db, auth.org_id, include_ended)]


@router.post("/invitations", status_code=status.HTTP_201_CREATED, response_model=InvitationCreated)
def create_invitation(body: InvitationCreate, auth: Manager, db: DBDep):
    """Invite by email (an email is queued and the link is returned too) or create a link.
    Only owners may invite owners."""
    if body.role == Role.owner and not allows(auth.role, "members.manage_owners"):
        raise Forbidden("members.manage_owners")
    if body.kind == "email" and not body.email:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter the email address to invite.")
    expires = dt.timedelta(days=body.expires_in_days)
    if body.expires_at is not None:
        at = body.expires_at if body.expires_at.tzinfo else body.expires_at.replace(tzinfo=dt.UTC)
        expires = at - dt.datetime.now(dt.UTC)
        if not dt.timedelta(minutes=5) <= expires <= dt.timedelta(days=90, minutes=5):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "Choose an expiry between now and 90 days from now.")
    try:
        c = inv.create(db, company_id=auth.company_id, org_id=auth.org_id, inviter=auth.user, kind=body.kind,
                       role=body.role, email=body.email, project_id=body.project_id,
                       expires_in=expires, max_uses=body.max_uses)
    except inv.InvitationError as e:
        return _refused(e)
    return _out(c.invitation, InvitationCreated, mail_job_id=c.mail_job_id)


@router.post("/invitations/{invitation_id}/revoke", response_model=InvitationOut,
             responses={404: {"description": "Not found"}})
def revoke_invitation(invitation_id: uuid.UUID, auth: Manager, db: DBDep):
    """End an invitation now; its link stops working at once."""
    try:
        return _out(inv.revoke(db, auth.org_id, invitation_id, auth.user.id))
    except inv.InvitationError as e:
        return _refused(e)


@router.get("/invitations/by-token/{token}", response_model=InvitationPreview, responses=ERRORS)
def preview_invitation(token: str, db: DBDep):
    """What an invitation link offers (workspace, role, project) and whether it can still be accepted.
    Needs no sign-in: holding the link is enough to see this."""
    try:
        p = inv.preview(db, token)
    except inv.InvitationError as e:
        return _refused(e)
    i = p.invitation
    return InvitationPreview(state=p.state, valid=p.state == "pending",
                             reason=None if p.state == "pending" else p.state, workspace_name=p.workspace_name, org_name=p.org_name, role=i.role,
                             project_title=p.project_title, invited_by=p.invited_by, kind=i.kind,
                             email=i.email, expires_at=i.expires_at)


@router.post("/invitations/by-token/{token}/accept", response_model=InvitationAccepted,
             responses={**ERRORS, 403: {"description": "Sent to a different email address"}})
def accept_invitation(token: str, auth: AuthDep, db: DBDep):
    """Join the inviting workspace with the invitation's role (and project role, if it names a project)
    and make it the active workspace. Other workspaces are kept. Accepting again is a no-op."""
    try:
        a = inv.accept(db, token, auth.user)
    except inv.InvitationError as e:
        return _refused(e)
    i = a.invitation
    if auth.session is not None:
        sessions.set_active(db, auth.session.id, i.company_id, i.org_id)
    return InvitationAccepted(company_id=i.company_id, org_id=i.org_id, role=a.role, project_id=i.project_id,
                              joined=a.joined)
