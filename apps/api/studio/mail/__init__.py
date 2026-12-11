# SPDX-License-Identifier: AGPL-3.0-or-later
"""Outgoing email: one `Message` shape and three backends chosen by STUDIO_MAIL_BACKEND.

    console  dev: the message is written to the log (the default)
    smtp     STUDIO_SMTP_URL (smtp://user:pass@host:port, smtps://... for implicit TLS,
             ?starttls=1 for STARTTLS) and STUDIO_MAIL_FROM
    fake     tests (forced when STUDIO_ENV=test): messages are collected in FAKE_OUTBOX

Callers never send inline: they queue the `mail.send` job (`queue_mail`), so a slow or broken SMTP
server never blocks a request, and a failure is visible as a failed job.
"""
from __future__ import annotations

import dataclasses
import importlib
import logging
import smtplib
import ssl
import threading
import uuid
from email.message import EmailMessage
from collections.abc import Callable
from typing import Protocol
from urllib.parse import parse_qs, unquote, urlparse

from sqlalchemy.orm import Session as DB

from studio.config import get_settings

log = logging.getLogger("studio.mail")


@dataclasses.dataclass(frozen=True)
class Message:
    to: str
    subject: str
    text: str
    html: str | None = None

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


class MailError(RuntimeError):
    pass


class Mailer(Protocol):
    name: str

    def send(self, msg: Message) -> None: ...


class ConsoleMailer:
    name = "console"

    def send(self, msg: Message) -> None:
        log.warning("mail (console backend) to=%s subject=%s\n%s", msg.to, msg.subject, msg.text)


class FakeMailer:
    """Collects messages; tests read `outbox` and may set `fail_with` to make sends raise."""

    name = "fake"

    def __init__(self) -> None:
        self.outbox: list[Message] = []
        self.fail_with: str | None = None
        self._lock = threading.Lock()

    def send(self, msg: Message) -> None:
        if self.fail_with:
            raise MailError(self.fail_with)
        with self._lock:
            self.outbox.append(msg)

    def reset(self) -> None:
        with self._lock:
            self.outbox.clear()
        self.fail_with = None


FAKE_OUTBOX = FakeMailer()


class SMTPMailer:
    name = "smtp"

    def __init__(self, url: str, sender: str, timeout: float = 20):
        u = urlparse(url)
        if u.scheme not in ("smtp", "smtps") or not u.hostname:
            raise MailError("STUDIO_SMTP_URL must look like smtp://user:pass@host:587")
        self.implicit_tls = u.scheme == "smtps"
        self.starttls = parse_qs(u.query).get("starttls", ["0"])[0] in ("1", "true", "yes")
        self.host = u.hostname
        self.port = u.port or (465 if self.implicit_tls else 25)
        self.user = unquote(u.username) if u.username else None
        self.password = unquote(u.password) if u.password else None
        self.sender = sender
        self.timeout = timeout

    def _connect(self) -> smtplib.SMTP:
        if self.implicit_tls:
            return smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout,
                                    context=ssl.create_default_context())
        return smtplib.SMTP(self.host, self.port, timeout=self.timeout)

    def send(self, msg: Message) -> None:
        em = EmailMessage()
        em["From"], em["To"], em["Subject"] = self.sender, msg.to, msg.subject
        em.set_content(msg.text)
        if msg.html:
            em.add_alternative(msg.html, subtype="html")
        try:
            with self._connect() as s:
                if self.starttls:
                    s.starttls(context=ssl.create_default_context())
                if self.user:
                    s.login(self.user, self.password or "")
                s.send_message(em)
        except (OSError, smtplib.SMTPException) as e:
            raise MailError(f"SMTP send to {msg.to} failed: {type(e).__name__}: {e}") from e


def get_mailer() -> Mailer:
    s = get_settings()
    backend = "fake" if s.is_test else s.mail_backend
    if backend == "fake":
        return FAKE_OUTBOX
    if backend == "smtp":
        if not s.smtp_url:
            raise MailError("STUDIO_MAIL_BACKEND=smtp needs STUDIO_SMTP_URL")
        return SMTPMailer(s.smtp_url, s.mail_from)
    return ConsoleMailer()


# --- templates: messages rendered when the job runs -------------------------------------------
# A message that must carry a secret (an invitation link) is queued as a template name and its
# parameters, never as text, so the secret is not stored in the job's input. The renderer runs in the
# job, acting for the job's company, and may return None to skip sending (e.g. invitation revoked).

Renderer = Callable[[DB, dict], "Message | None"]
TEMPLATES: dict[str, Renderer] = {}
TEMPLATE_MODULES = ["studio.people.invitations"]


def template(name: str):
    def deco(fn: Renderer) -> Renderer:
        TEMPLATES[name] = fn
        return fn
    return deco


def render(db: DB, name: str, params: dict) -> Message | None:
    for mod in TEMPLATE_MODULES:
        importlib.import_module(mod)
    if name not in TEMPLATES:
        raise MailError(f"unknown mail template {name!r}")
    return TEMPLATES[name](db, params)


def queue_mail(db: DB, company_id: uuid.UUID, msg: Message, *, created_by: uuid.UUID | None = None,
               project_id: uuid.UUID | None = None):
    """Queue a `mail.send` job in the caller's transaction (company set). Returns the job."""
    from studio.jobs import queue

    return queue.enqueue(db, company_id, "mail.send", msg.as_dict(), created_by=created_by,
                         project_id=project_id)


def queue_template(db: DB, company_id: uuid.UUID, name: str, params: dict, *,
                   created_by: uuid.UUID | None = None, project_id: uuid.UUID | None = None):
    """Queue a `mail.send` job whose message is rendered from a template when it runs."""
    from studio.jobs import queue

    return queue.enqueue(db, company_id, "mail.send", {"template": name, "params": params},
                         created_by=created_by, project_id=project_id)
