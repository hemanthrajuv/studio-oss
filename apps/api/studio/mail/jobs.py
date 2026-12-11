# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `mail.send` job: sends one message through the configured mailer (retried with backoff).

Input is either a literal message (`to`, `subject`, `text`, `html`) or a template name and its
parameters, rendered now (see studio.mail templates); a template may decide not to send.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.mail import Message, get_mailer, render


class MailInput(BaseModel):
    to: str | None = Field(default=None, max_length=320)
    subject: str | None = Field(default=None, max_length=500)
    text: str | None = None
    html: str | None = None
    template: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _one_kind(self):
        if not self.template and not (self.to and self.subject and self.text is not None):
            raise ValueError("give either to, subject and text, or a template")
        return self


@handler("mail.send", pool="llm", input_model=MailInput)
def send(ctx: JobContext) -> dict:
    args = MailInput(**ctx.input)
    if args.template:
        with tenant_session(ctx.company_id) as db:
            msg = render(db, args.template, args.params)
        if msg is None:
            return {"sent": False, "template": args.template, "reason": "nothing to send"}
    else:
        msg = Message(args.to, args.subject, args.text, args.html)
    mailer = get_mailer()
    mailer.send(msg)
    return {"sent": True, "to": msg.to, "backend": mailer.name}
