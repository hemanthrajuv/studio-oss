# SPDX-License-Identifier: AGPL-3.0-or-later
"""Invitations: bring a person into a workspace (and optionally one project) with a role.

Tokens. A token is 32 bytes, URL-safe, derived as HMAC-SHA256(secret key, invitation id); the database
holds only sha256(token). So the database alone cannot accept an invitation, yet the inviter can copy a
pending invitation's link again from the Team page. Rotating STUDIO_SECRET_KEY ends every outstanding
link (they stop matching their stored hash).

Accepting happens before the person is a member of the inviting company, so the token is resolved
through the SECURITY DEFINER function `invitation_by_token_hash()`, and the transaction then acts for
that company.
"""
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import hashlib
import hmac
import re
import uuid

from sqlalchemy import ForeignKey, LargeBinary, Text, func, select, text, update
from sqlalchemy.dialects.postgresql import CITEXT, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session as DB

from studio.config import get_settings
from studio.db import set_company
from studio.db.models import (NOW, Base, Company, Membership, Organisation, Project, ProjectMember, RoleType,
                              User)
from studio.mail import Message, queue_template, template

DEFAULT_DAYS = 7
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(CITEXT)
    role: Mapped[str] = mapped_column(RoleType)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    max_uses: Mapped[int] = mapped_column(server_default=text("1"))
    uses: Mapped[int] = mapped_column(server_default=text("0"))
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class InvitationAcceptance(Base):
    __tablename__ = "invitation_acceptances"
    invitation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    at: Mapped[dt.datetime] = mapped_column(server_default=NOW)


class InvitationError(Exception):
    """A refused invitation action. `code` is stable for the web app; `status` the HTTP status."""

    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# --- tokens -----------------------------------------------------------------------------------

def token_for(invitation_id: uuid.UUID) -> str:
    key = get_settings().secret_key.encode()
    mac = hmac.new(key, b"studio.invitation:" + invitation_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def url_for(token: str) -> str:
    origin = get_settings().app_origin.split(",")[0].rstrip("/")
    return f"{origin}/invite/{token}"


# --- state ------------------------------------------------------------------------------------

def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def state_of(inv: Invitation, now: dt.datetime | None = None) -> str:
    """pending, revoked, expired or used_up (in that order of precedence after pending)."""
    now = now or _now()
    if inv.revoked_at is not None:
        return "revoked"
    if inv.expires_at <= now:
        return "expired"
    if inv.uses >= inv.max_uses:
        return "used_up"
    return "pending"


PENDING = "revoked_at is null and expires_at > now() and uses < max_uses"


def pending_count(db: DB, org_id: uuid.UUID) -> int:
    """Pending invitations of an organisation (company set). Used for team mode."""
    return db.scalar(select(func.count()).select_from(Invitation).where(
        Invitation.org_id == org_id, Invitation.revoked_at.is_(None), Invitation.expires_at > func.now(),
        Invitation.uses < Invitation.max_uses)) or 0


# --- create, list, revoke ---------------------------------------------------------------------

@dataclasses.dataclass
class Created:
    invitation: Invitation
    token: str
    mail_job_id: uuid.UUID | None


def create(db: DB, *, company_id: uuid.UUID, org_id: uuid.UUID, inviter: User, kind: str, role: str,
           email: str | None = None, project_id: uuid.UUID | None = None,
           expires_in: dt.timedelta = dt.timedelta(days=DEFAULT_DAYS),
           max_uses: int = 1) -> Created:
    """Create an invitation (company set). The caller has checked the inviter's permissions and the
    owner ceiling. An email invitation queues its email and is bound to that address, one use."""
    if kind == "email":
        email = (email or "").strip()
        if not EMAIL.match(email):
            raise InvitationError("invalid_email", "Enter a valid email address.", 422)
        max_uses = 1
        existing = db.scalar(select(User.id).where(User.email == email))
        if existing and db.get(Membership, (org_id, existing)):
            raise InvitationError("already_member", f"{email} is already in this workspace.", 409)
    else:
        email = None
    project = None
    if project_id is not None:
        project = db.get(Project, project_id)
        if project is None or project.org_id != org_id:
            raise InvitationError("unknown_project", "That project is not in this workspace.", 422)

    inv = Invitation(id=uuid.uuid4(), company_id=company_id, org_id=org_id, project_id=project_id,
                     kind=kind, email=email, role=role, max_uses=max_uses,
                     expires_at=_now() + expires_in, created_by=inviter.id)
    token = token_for(inv.id)
    inv.token_hash = hash_token(token)
    db.add(inv)
    db.flush()
    db.refresh(inv)

    job_id = None
    if kind == "email":
        job = queue_template(db, company_id, "invitation", {"invitation_id": str(inv.id)},
                             created_by=inviter.id, project_id=project_id)
        job_id = job.id
    return Created(inv, token, job_id)


@template("invitation")
def invitation_email(db: DB, params: dict) -> Message | None:
    """The invitation email, rendered when the mail job runs (the link is derived, never stored).
    Nothing is sent when the invitation was revoked or has ended meanwhile."""
    inv = db.get(Invitation, uuid.UUID(params["invitation_id"]))
    if inv is None or inv.kind != "email" or state_of(inv) != "pending":
        return None
    company = db.get(Company, inv.company_id)
    project = db.get(Project, inv.project_id) if inv.project_id else None
    inviter = db.get(User, inv.created_by) if inv.created_by else None
    who = inviter.name if inviter else "Someone"
    where = f" on the project \u201c{project.title}\u201d" if project else ""
    link = url_for(token_for(inv.id))
    body = (f"{who} invited you to join {company.name if company else 'their workspace'} on Studio"
            f" as {inv.role}{where}.\n\nAccept the invitation:\n{link}\n\n"
            f"The link works until {inv.expires_at:%d %b %Y}.")
    return Message(inv.email, f"{who} invited you to Studio", body)


def list_for(db: DB, org_id: uuid.UUID, include_ended: bool = False) -> list[Invitation]:
    q = select(Invitation).where(Invitation.org_id == org_id).order_by(Invitation.created_at.desc())
    rows = list(db.scalars(q))
    return rows if include_ended else [i for i in rows if state_of(i) == "pending"]


def revoke(db: DB, org_id: uuid.UUID, invitation_id: uuid.UUID, by: uuid.UUID) -> Invitation:
    inv = db.get(Invitation, invitation_id)
    if inv is None or inv.org_id != org_id:
        raise InvitationError("not_found", "Invitation not found.", 404)
    if inv.revoked_at is None:
        inv.revoked_at, inv.revoked_by = _now(), by
        db.flush()
    return inv


# --- by token ---------------------------------------------------------------------------------

def by_token(db: DB, token: str) -> Invitation | None:
    """The invitation a token names, with the transaction switched to its company; None if unknown."""
    if not token or len(token) > 200:
        return None
    row = db.execute(text("select id, company_id from invitation_by_token_hash(:h)"),
                     {"h": hash_token(token)}).first()
    if row is None:
        return None
    set_company(db, row.company_id)
    return db.get(Invitation, row.id)


@dataclasses.dataclass
class Preview:
    invitation: Invitation
    state: str
    workspace_name: str
    org_name: str
    project_title: str | None
    invited_by: str | None


def preview(db: DB, token: str) -> Preview:
    inv = by_token(db, token)
    if inv is None:
        raise InvitationError("not_found", "This invitation link is not valid.", 404)
    company = db.get(Company, inv.company_id)
    org = db.get(Organisation, inv.org_id)
    project = db.get(Project, inv.project_id) if inv.project_id else None
    inviter = db.get(User, inv.created_by) if inv.created_by else None
    return Preview(inv, state_of(inv), company.name if company else "", org.name if org else "",
                   project.title if project else None, inviter.name if inviter else None)


REFUSALS = {
    "expired": ("This invitation has expired. Ask for a new one.", 410),
    "revoked": ("This invitation is no longer valid.", 410),
    "used_up": ("This invitation link is no longer valid: it has been used as many times as allowed.", 410),
}


@dataclasses.dataclass
class Accepted:
    invitation: Invitation
    joined: bool          # False when the person was already a member (nothing changed)
    role: str             # their workspace role after accepting


def accept(db: DB, token: str, user: User) -> Accepted:
    """Add `user` to the inviting workspace. Leaves the transaction acting for that company.
    Never touches the person's other workspaces."""
    inv = by_token(db, token)
    if inv is None:
        raise InvitationError("not_found", "This invitation link is not valid.", 404)
    db.refresh(inv, with_for_update=True)  # one acceptance at a time per invitation
    state = state_of(inv)
    if state != "pending":
        msg, status = REFUSALS[state]
        raise InvitationError(state, msg, status)
    if inv.kind == "email" and (inv.email or "").lower() != user.email.lower():
        raise InvitationError("wrong_email", "This invitation was sent to a different email address. "
                              "Sign in with that address to accept it.", 403)

    existing = db.get(Membership, (inv.org_id, user.id))
    if existing is not None:
        return Accepted(inv, joined=False, role=existing.role)

    used = db.execute(update(Invitation).where(Invitation.id == inv.id, Invitation.uses < Invitation.max_uses)
                      .values(uses=Invitation.uses + 1)).rowcount
    if used != 1:
        msg, status = REFUSALS["used_up"]
        raise InvitationError("used_up", msg, status)
    db.add(Membership(company_id=inv.company_id, org_id=inv.org_id, user_id=user.id, role=inv.role,
                      invited_by=inv.created_by))
    db.flush()
    if inv.project_id is not None and db.get(ProjectMember, (inv.project_id, user.id)) is None:
        db.add(ProjectMember(company_id=inv.company_id, project_id=inv.project_id, user_id=user.id,
                             role=inv.role, added_by=inv.created_by))
    db.add(InvitationAcceptance(invitation_id=inv.id, company_id=inv.company_id, user_id=user.id))
    db.flush()
    db.refresh(inv)
    return Accepted(inv, joined=True, role=inv.role)
