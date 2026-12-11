# SPDX-License-Identifier: AGPL-3.0-or-later
"""In-app notifications (the bell) and the per-person settings that govern task email.

`notify()` is the one writer, used by tasks and budgets here and available to later changes. A
notification belongs to one person in one workspace (company_id + row-level security like every tenant
table), so the bell lists the active workspace's notifications.
"""
from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, Text, func, select, text, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session as DB

from studio.config import get_settings
from studio.db.models import NOW, Base, User
from studio.deps import AuthDep, DBDep, not_found
from studio.mail import Message, queue_mail


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=NOW)
    read_at: Mapped[dt.datetime | None]


def notify(db: DB, company_id: uuid.UUID, user_id: uuid.UUID, kind: str, text_: str, *,
           link: str | None = None, project_id: uuid.UUID | None = None) -> Notification:
    """Add an unread notification for `user_id` in the caller's transaction (company set)."""
    n = Notification(company_id=company_id, user_id=user_id, kind=kind, text=text_, link=link,
                     project_id=project_id)
    db.add(n)
    db.flush()
    return n


def wants_task_emails(db: DB, user_id: uuid.UUID) -> bool:
    return bool(db.scalar(text("select task_emails from users where id = :u"), {"u": user_id}))


def email(db: DB, company_id: uuid.UUID, user_id: uuid.UUID, subject: str, body: str, *,
          link: str | None = None, created_by: uuid.UUID | None = None,
          project_id: uuid.UUID | None = None) -> bool:
    """Queue an email to `user_id` when they have task emails on. Returns whether one was queued."""
    if not wants_task_emails(db, user_id):
        return False
    to = db.scalar(select(User.email).where(User.id == user_id))
    if not to:
        return False
    if link:
        body = f"{body}\n\n{get_settings().app_origin.split(',')[0].rstrip('/')}{link}"
    queue_mail(db, company_id, Message(to=to, subject=subject, text=body), created_by=created_by,
               project_id=project_id)
    return True


# --- routes ------------------------------------------------------------------------------------

router = APIRouter(tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    text: str
    link: str | None
    project_id: uuid.UUID | None
    created_at: dt.datetime
    read_at: dt.datetime | None


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread: int


class MeSettingsPatch(BaseModel):
    task_emails: bool | None = None
    read_speed: float | None = Field(None, ge=0.5, le=2.0)


class MeSettingsOut(BaseModel):
    task_emails: bool
    read_speed: float


def _mine(auth):
    return (Notification.user_id == auth.user.id, Notification.company_id == auth.company_id)


@router.get("/notifications", response_model=NotificationList)
def list_notifications(auth: AuthDep, db: DBDep, limit: int = 50) -> NotificationList:
    """The person's latest notifications in the active workspace, newest first, and the unread count."""
    limit = max(1, min(limit, 200))
    items = db.scalars(select(Notification).where(*_mine(auth))
                       .order_by(Notification.created_at.desc(), Notification.id).limit(limit)).all()
    unread = db.scalar(select(func.count()).select_from(Notification)
                       .where(*_mine(auth), Notification.read_at.is_(None))) or 0
    return NotificationList(items=[NotificationOut.model_validate(n) for n in items], unread=unread)


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def read_notification(notification_id: uuid.UUID, auth: AuthDep, db: DBDep) -> Notification:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != auth.user.id:
        raise not_found("Notification not found.")
    if n.read_at is None:
        n.read_at = db.scalar(select(func.now()))
        db.flush()
    return n


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
def read_all(auth: AuthDep, db: DBDep) -> None:
    db.execute(update(Notification).where(*_mine(auth), Notification.read_at.is_(None))
               .values(read_at=func.now()))


def _settings(db: DB, user_id: uuid.UUID) -> MeSettingsOut:
    from studio.readaloud.speed import get_read_speed

    return MeSettingsOut(task_emails=wants_task_emails(db, user_id), read_speed=get_read_speed(db, user_id))


@router.get("/me/settings", response_model=MeSettingsOut)
def get_settings_(auth: AuthDep, db: DBDep) -> MeSettingsOut:
    """Personal settings: task email on or off, and reading speed for read-aloud."""
    return _settings(db, auth.user.id)


@router.patch("/me/settings", response_model=MeSettingsOut)
def patch_settings(body: MeSettingsPatch, auth: AuthDep, db: DBDep) -> MeSettingsOut:
    """Change personal settings: whether task assignments are also emailed, and reading speed."""
    from studio.readaloud.speed import set_read_speed

    if body.task_emails is not None:
        db.execute(text("update users set task_emails = :v where id = :u"),
                   {"v": body.task_emails, "u": auth.user.id})
    if body.read_speed is not None:
        try:
            set_read_speed(db, auth.user.id, body.read_speed)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    return _settings(db, auth.user.id)
