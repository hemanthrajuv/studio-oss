# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quote routes: read a quote (with what is left of the budget) and say yes to it.

GET /quotes/{id}            projects.view on the quote's project
POST /quotes/{id}/accept    generation.spend when the quote costs money or carries licence warnings, else
                            generation.run; refusals are 409 with a code (quote_expired and price_changed
                            name the fresh quote), over_budget names the budget, the spend and the shortfall
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import perms, quotes
from studio.generation.models import GenerationRun, Quote
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["quotes"])

ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]


class RunCost(BaseModel):
    run_id: uuid.UUID
    job_id: uuid.UUID | None
    state: str
    cost_usd: float
    gpu_seconds: float | None
    error: str | None


class QuoteOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    purpose: str
    state: str
    items: list[dict[str, Any]]
    total_usd: float
    gpu_seconds: float
    warnings: list[dict[str, Any]]
    expires_at: dt.datetime
    needs_yes: bool = Field(description="Open and paid (or with warnings): nothing runs until accepted.")
    needs_spend_right: bool
    can_accept: bool = Field(description="Whether the person reading may accept it.")
    run_count: int
    accepted_by: uuid.UUID | None
    accepted_at: dt.datetime | None
    accepted_via: str | None
    acknowledged: list[str]
    replaced_by: uuid.UUID | None
    retry_of: uuid.UUID | None
    created_by: uuid.UUID | None
    created_at: dt.datetime
    budget: dict[str, Any] | None
    runs: list[RunCost] = Field(description="Runs made from this quote with their actual cost.")
    message: str | None = None


class AcceptIn(BaseModel):
    acknowledged: list[str] = Field(default=[], description="Warning keys (`model_id:code`) acknowledged.")
    via: str = Field(default="app", description="`app` or `copilot`; API tokens are recorded as `token`.")


class AcceptOut(BaseModel):
    quote: QuoteOut
    job_ids: list[uuid.UUID]


def quote_out(db, auth: Auth, q: Quote) -> QuoteOut:
    runs = db.scalars(select(GenerationRun).where(GenerationRun.quote_id == q.id).order_by(GenerationRun.started_at))
    role = auth.project_role or auth.role
    budget = quotes.budget_summary(db, q) if q.state == "open" else None
    needs_yes = q.state == "open" and quotes.needs_spend_right(q)
    return QuoteOut(
        id=q.id, project_id=q.project_id, purpose=q.purpose, state=q.state, items=q.items or [],
        total_usd=float(q.total_usd), gpu_seconds=float(q.gpu_seconds), warnings=q.warnings or [],
        expires_at=q.expires_at, needs_yes=needs_yes, needs_spend_right=quotes.needs_spend_right(q),
        can_accept=q.state == "open" and quotes.may_accept(role, q) is None,
        run_count=len((q.request or {}).get("runs") or []), accepted_by=q.accepted_by, accepted_at=q.accepted_at,
        accepted_via=q.accepted_via, acknowledged=q.acknowledged or [], replaced_by=q.replaced_by,
        retry_of=q.retry_of, created_by=q.created_by, created_at=q.created_at, budget=budget,
        runs=[RunCost(run_id=r.id, job_id=r.job_id, state=r.state, cost_usd=float(r.cost_usd or 0),
                      gpu_seconds=None if r.gpu_seconds is None else float(r.gpu_seconds), error=r.error)
              for r in runs],
        message="Quote required: nothing runs until someone with spending rights accepts it." if needs_yes else None)


def load_quote(db, auth: Auth, quote_id: uuid.UUID) -> Quote:
    q = db.get(Quote, quote_id)
    if q is None:
        raise not_found("No such quote.")
    load_project(db, auth, q.project_id)
    return q


def refusal_response(r: quotes.Refusal) -> JSONResponse:
    """A refusal returned (not raised) so the transaction keeps any replacement quote it wrote."""
    return JSONResponse({"detail": r.detail, "error": r.error, **r.extra}, status_code=r.status)


def via_of(auth: Auth, asked: str) -> str:
    if auth.via != "session":
        return "token"
    return asked if asked in ("app", "copilot") else "app"


@router.get("/quotes/{quote_id}", openapi_extra={"x-agent-tool": {"name": "get_quote", "kind": "read", "summary": "Read quote {quote_id}"}})
def get_quote(quote_id: uuid.UUID, auth: ItemView, db: DBDep) -> QuoteOut:
    return quote_out(db, auth, load_quote(db, auth, quote_id))


@router.post("/quotes/{quote_id}/accept", openapi_extra={"x-agent-tool": {"name": "approve_quote", "kind": "spend", "summary": "Say yes to quote {quote_id} and start the work"}}, responses={409: {"description": "Refused; see `error`."}})
@activity.logged
def accept_quote(quote_id: uuid.UUID, body: AcceptIn, auth: ItemRun, db: DBDep) -> AcceptOut:
    q = load_quote(db, auth, quote_id)
    missing = quotes.may_accept(auth.project_role or auth.role, q)
    if missing:
        raise ApiError(403, "forbidden",
                       "Saying yes to this quote needs spending rights. Send it to an owner, producer or "
                       "director on the project.", permission=missing, quote_id=str(q.id))
    result = quotes.accept(db, auth, q, acknowledged=body.acknowledged, via=via_of(auth, body.via))
    if isinstance(result, quotes.Refusal):
        return refusal_response(result)  # type: ignore[return-value]
    activity.record(db, auth, q.project_id, "accepted", perms.QUOTE, q.id,
                    f"{auth.user.name or 'Someone'} accepted a quote for {quotes.money(q.total_usd)} "
                    f"({len(result)} run{'s' if len(result) != 1 else ''})",
                    {"total_usd": str(q.total_usd), "via": q.accepted_via})
    return AcceptOut(quote=quote_out(db, auth, q), job_ids=result)
