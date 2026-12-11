# SPDX-License-Identifier: AGPL-3.0-or-later
"""Copilot routes (design: "Copilot conversation and reply loop", "Confirm").

POST /copilot/threads                       copilot.use: start a conversation (optionally about a project)
GET  /copilot/threads/{id}                  the author only: messages and action cards
POST /copilot/threads/{id}/messages         the author only: ask; queues `copilot.reply` (stream its job)
POST /copilot/actions/{id}/confirm          the author only: do it (spend: the quote is the yes)
POST /copilot/actions/{id}/dismiss          the author only: nothing changes

Session only: `copilot.use` is never granted to an API token, and clients and guests do not hold it. Another
person's thread or action answers 404, as if it did not exist.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.agent.dispatch import Caller, dispatch
from studio.copilot import perms
from studio.copilot.models import CopilotAction, CopilotMessage, CopilotThread
from studio.copilot.reply import EXPIRY, model_name, quote_snapshot
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.jobs import queue
from studio.projects.errors import ApiError

router = APIRouter(tags=["copilot"])

Use = Annotated[Auth, Depends(require(perms.COPILOT_USE, project_param=None))]


class CopilotThreadIn(BaseModel):
    project_id: uuid.UUID | None = None


class CopilotPage(BaseModel):
    route: str = Field(default="", max_length=200, description="The page, e.g. `board` or `/projects/[id]/board`.")
    project_id: uuid.UUID | None = None
    subject_refs: dict[str, str] = Field(default={}, description="Ids on the page: shot_id, take_id, trace_id...")


class CopilotMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    page: CopilotPage = CopilotPage()


class CopilotActionOut(BaseModel):
    id: uuid.UUID
    message_id: uuid.UUID | None
    tool: str
    args: dict[str, Any]
    summary: str
    kind: str
    quote_id: uuid.UUID | None
    quote: dict[str, Any] | None
    status: str
    result_status: int | None
    result: Any
    created_at: dt.datetime
    expires_at: dt.datetime
    confirmed_at: dt.datetime | None


class CopilotMessageOut(BaseModel):
    id: uuid.UUID
    role: str
    text: str
    page: dict[str, Any]
    citations: list[Any]
    job_id: uuid.UUID | None
    created_at: dt.datetime


class CopilotThreadOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    created_at: dt.datetime
    model: str
    messages: list[CopilotMessageOut]
    actions: list[CopilotActionOut]


class CopilotAsked(BaseModel):
    message: CopilotMessageOut
    job_id: uuid.UUID


def action_out(a: CopilotAction) -> CopilotActionOut:
    return CopilotActionOut(id=a.id, message_id=a.message_id, tool=a.tool, args=a.args or {}, summary=a.summary,
                     kind=a.kind, quote_id=a.quote_id, quote=a.quote, status=a.status, result_status=a.result_status,
                     result=a.result, created_at=a.created_at, expires_at=a.expires_at, confirmed_at=a.confirmed_at)


def message_out(m: CopilotMessage) -> CopilotMessageOut:
    return CopilotMessageOut(id=m.id, role=m.role, text=m.text, page=m.page or {}, citations=m.citations or [],
                      job_id=m.job_id, created_at=m.created_at)


def own_thread(db, auth: Auth, thread_id: uuid.UUID) -> CopilotThread:
    t = db.get(CopilotThread, thread_id)
    if t is None or t.user_id != auth.user.id:
        raise not_found("No such conversation.")
    return t


def own_action(db, auth: Auth, action_id: uuid.UUID) -> CopilotAction:
    a = db.get(CopilotAction, action_id)
    if a is None or a.user_id != auth.user.id:
        raise not_found("No such action.")
    return a


def caller_of(auth: Auth, project_id: uuid.UUID | None) -> Caller:
    return Caller(via="copilot", company_id=auth.company_id, user_id=auth.user.id, project_id=project_id)


@router.post("/copilot/threads", status_code=status.HTTP_201_CREATED)
def start_thread(body: CopilotThreadIn, auth: Use, db: DBDep) -> CopilotThreadOut:
    if body.project_id is not None:
        load_project(db, auth, body.project_id)
    t = CopilotThread(company_id=auth.company_id, project_id=body.project_id, user_id=auth.user.id)
    db.add(t)
    db.flush()
    db.refresh(t)
    return CopilotThreadOut(id=t.id, project_id=t.project_id, created_at=t.created_at, model=model_name(),
                     messages=[], actions=[])


@router.get("/copilot/threads/{thread_id}")
def get_thread(thread_id: uuid.UUID, auth: Use, db: DBDep) -> CopilotThreadOut:
    t = own_thread(db, auth, thread_id)
    msgs = db.scalars(select(CopilotMessage).where(CopilotMessage.thread_id == t.id)
                      .order_by(CopilotMessage.created_at)).all()
    acts = db.scalars(select(CopilotAction).where(CopilotAction.thread_id == t.id)
                      .order_by(CopilotAction.created_at)).all()
    now = dt.datetime.now(dt.UTC)
    for a in acts:
        if a.status in ("proposed", "needs_reconfirm") and a.expires_at <= now:
            a.status = "expired"
    return CopilotThreadOut(id=t.id, project_id=t.project_id, created_at=t.created_at, model=model_name(),
                     messages=[message_out(m) for m in msgs], actions=[action_out(a) for a in acts])


@router.post("/copilot/threads/{thread_id}/messages", status_code=status.HTTP_202_ACCEPTED)
def ask(thread_id: uuid.UUID, body: CopilotMessageIn, auth: Use, db: DBDep) -> CopilotAsked:
    """Store the question and queue the reply. Answering reads; it never changes anything."""
    t = own_thread(db, auth, thread_id)
    project_id = body.page.project_id or t.project_id
    if project_id is not None:
        load_project(db, auth, project_id)
    page = body.page.model_dump(mode="json")
    page["project_id"] = str(project_id) if project_id else None
    m = CopilotMessage(company_id=auth.company_id, thread_id=t.id, role="user", text=body.text, page=page)
    db.add(m)
    db.flush()
    job = queue.enqueue(db, auth.company_id, "copilot.reply", {"thread_id": str(t.id), "message_id": str(m.id)},
                        project_id=project_id, created_by=auth.user.id)
    m.job_id = job.id
    db.flush()
    db.refresh(m)
    return CopilotAsked(message=message_out(m), job_id=job.id)


def _refuse(a: CopilotAction, status_code: int, body: Any) -> None:
    a.status, a.result_status, a.result = "refused", status_code, body


@router.post("/copilot/actions/{action_id}/confirm")
def confirm(action_id: uuid.UUID, auth: Use, db: DBDep) -> CopilotActionOut:
    """Carry out a proposed action as the person, through the same API operation as the app's button.
    Spending: the quote is read again; a changed or expired quote comes back as `needs_reconfirm`."""
    a = own_action(db, auth, action_id)
    if a.status not in ("proposed", "needs_reconfirm"):
        raise ApiError(409, "not_open", f"This action is already {a.status}.", status=a.status)
    now = dt.datetime.now(dt.UTC)
    if a.expires_at <= now:
        a.status = "expired"
        db.flush()
        raise ApiError(409, "action_expired", "This card expired (10 minutes). Ask again for a fresh one.")
    thread = db.get(CopilotThread, a.thread_id)
    caller = caller_of(auth, thread.project_id if thread else None)
    if a.kind == "spend" and a.quote_id is not None:
        q = dispatch(caller, "get_quote", {"quote_id": str(a.quote_id)})
        if not q.ok:
            _refuse(a, q.status, q.body)
            db.flush()
            return action_out(a)
        snap = quote_snapshot(q.body)
        if (a.quote or {}).get("total_usd") != snap.get("total_usd"):  # the card showed another price
            a.quote, a.status, a.expires_at = snap, "needs_reconfirm", now + EXPIRY
            db.flush()
            return action_out(a)
    # generation-core's accept is the authority on expiry and price: it refuses an expired or dearer quote
    # with a fresh one (new_quote_id), or names the quote that replaced it (replaced_by), and runs nothing.
    r = dispatch(caller, a.tool, a.args or {}, confirmed=True, action_id=a.id)
    body = r.body if isinstance(r.body, dict) else {"body": r.body}
    new_id = body.get("new_quote_id") or body.get("replaced_by")
    if a.kind == "spend" and r.status == 409 and new_id:
        fresh = dispatch(caller, "get_quote", {"quote_id": new_id})
        if fresh.ok:
            a.quote_id, a.args = uuid.UUID(new_id), {"quote_id": new_id}
            a.quote, a.status, a.expires_at = quote_snapshot(fresh.body), "needs_reconfirm", now + EXPIRY
            db.flush()
            return action_out(a)
    if r.ok:
        a.status, a.result_status, a.result, a.confirmed_at = "done", r.status, r.body, now
    else:
        _refuse(a, r.status, r.body)
    db.flush()
    return action_out(a)


@router.post("/copilot/actions/{action_id}/dismiss")
def dismiss(action_id: uuid.UUID, auth: Use, db: DBDep) -> CopilotActionOut:
    a = own_action(db, auth, action_id)
    if a.status not in ("proposed", "needs_reconfirm"):
        raise ApiError(409, "not_open", f"This action is already {a.status}.", status=a.status)
    a.status = "dismissed"
    db.flush()
    from studio.agent import audit
    audit.record(company_id=auth.company_id, agent="copilot", via="copilot", decision="dismissed", tool=a.tool,
                 args={}, user_id=auth.user.id, proposal_id=a.id)
    return action_out(a)
