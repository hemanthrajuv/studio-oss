# SPDX-License-Identifier: AGPL-3.0-or-later
"""Spend report (spend.view_all), its CSV export, and a person's own usage (spend.view_own)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db.models import Membership, Project, User
from studio.deps import Auth, DBDep, require
from studio.usage.models import UsageEvent

router = APIRouter(tags=["spend"])

ViewAll = Annotated[Auth, Depends(require("spend.view_all"))]
ViewOwn = Annotated[Auth, Depends(require("spend.view_own"))]

GroupBy = Literal["person", "project", "model"]
MAX_ENTRIES = 1000
CSV_COLUMNS = ["time", "person", "project", "source", "provider", "model", "cost_usd", "gpu_seconds", "ok", "ref"]


def _cell(v: str | None) -> str:
    """Text for a CSV cell that a spreadsheet will not run as a formula (names and titles are user input)."""
    v = v or ""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


class Totals(BaseModel):
    cost_usd: float
    gpu_hours: float
    entries: int


class Group(Totals):
    key: str | None = Field(description="user id, project id or model name; null for none (e.g. no project)")
    label: str


class Entry(BaseModel):
    id: uuid.UUID
    at: dt.datetime
    user_id: uuid.UUID | None
    person: str | None
    project_id: uuid.UUID | None
    project: str | None
    source: str
    provider: str
    model: str
    cost_usd: float
    gpu_seconds: float
    ok: bool
    ref: str
    corrects_id: uuid.UUID | None


class SpendReport(BaseModel):
    date_from: dt.date = Field(alias="from")
    date_to: dt.date = Field(alias="to")
    group_by: GroupBy
    groupings: list[GroupBy] = Field(description="Groupings that make sense here: no person in a solo workspace.")
    total: Totals
    groups: list[Group]
    entries: list[Entry] = Field(description=f"The entries behind the totals, newest first (at most {MAX_ENTRIES}).")
    entries_truncated: bool

    model_config = {"populate_by_name": True}


# --- query helpers ----------------------------------------------------------------------------

def _range(date_from: dt.date | None, date_to: dt.date | None) -> tuple[dt.date, dt.date]:
    to = date_to or dt.datetime.now(dt.UTC).date()
    frm = date_from or (to - dt.timedelta(days=29))
    if frm > to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The start date is after the end date.")
    return frm, to


def _filters(frm: dt.date, to: dt.date, project_id, user_id, model) -> list:
    start = dt.datetime.combine(frm, dt.time(), dt.UTC)
    end = dt.datetime.combine(to + dt.timedelta(days=1), dt.time(), dt.UTC)
    f = [UsageEvent.at >= start, UsageEvent.at < end]
    if project_id:
        f.append(UsageEvent.project_id == project_id)
    if user_id:
        f.append(UsageEvent.user_id == user_id)
    if model:
        f.append(UsageEvent.model == model)
    return f


def _totals(cost, gpu, n) -> dict:
    return {"cost_usd": float(cost or 0), "gpu_hours": float((gpu or Decimal(0)) / 3600), "entries": int(n or 0)}


def _team_mode(db: DB, auth: Auth) -> bool:
    """More than one member, or a pending invitation (design: solo and team mode)."""
    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == auth.org_id))
    if (members or 0) > 1:
        return True
    from studio.people.invitations import pending_count
    return pending_count(db, auth.org_id) > 0


def _entries(db: DB, filters: list, limit: int | None) -> list[Entry]:
    q = (select(UsageEvent, User.name, Project.title)
         .outerjoin(User, User.id == UsageEvent.user_id)
         .outerjoin(Project, Project.id == UsageEvent.project_id)
         .where(*filters).order_by(UsageEvent.at.desc(), UsageEvent.id))
    if limit is not None:
        q = q.limit(limit)
    return [Entry(id=e.id, at=e.at, user_id=e.user_id, person=name, project_id=e.project_id, project=title,
                  source=e.source, provider=e.provider, model=e.model, cost_usd=float(e.cost_usd),
                  gpu_seconds=float(e.gpu_seconds), ok=e.ok, ref=f"{e.ref_kind}:{e.ref_id}",
                  corrects_id=e.corrects_id)
            for e, name, title in db.execute(q)]


def _groups(db: DB, filters: list, group_by: GroupBy) -> list[Group]:
    agg = (func.sum(UsageEvent.cost_usd), func.sum(UsageEvent.gpu_seconds), func.count())
    if group_by == "person":
        q = (select(UsageEvent.user_id, User.name, *agg).outerjoin(User, User.id == UsageEvent.user_id)
             .group_by(UsageEvent.user_id, User.name))
        none_label = "No one (system)"
    elif group_by == "project":
        q = (select(UsageEvent.project_id, Project.title, *agg).outerjoin(Project, Project.id == UsageEvent.project_id)
             .group_by(UsageEvent.project_id, Project.title))
        none_label = "No project"
    else:
        q = select(UsageEvent.model, UsageEvent.model, *agg).group_by(UsageEvent.model)
        none_label = ""
    rows = db.execute(q.where(*filters)).all()
    out = [Group(key=str(k) if k is not None else None,
                 label=label or (none_label if k is None else "(deleted)"), **_totals(c, g, n))
           for k, label, c, g, n in rows]
    return sorted(out, key=lambda g: (-g.cost_usd, g.label))


def report(db: DB, auth: Auth, *, date_from, date_to, group_by: GroupBy, project_id=None, user_id=None,
           model=None, limit: int = 200) -> SpendReport:
    frm, to = _range(date_from, date_to)
    f = _filters(frm, to, project_id, user_id, model)
    cost, gpu, n = db.execute(select(func.sum(UsageEvent.cost_usd), func.sum(UsageEvent.gpu_seconds),
                                     func.count()).where(*f)).one()
    entries = _entries(db, f, limit + 1)
    groupings: list[GroupBy] = (["person"] if _team_mode(db, auth) else []) + ["project", "model"]
    return SpendReport(date_from=frm, date_to=to, group_by=group_by, groupings=groupings,
                       total=Totals(**_totals(cost, gpu, n)), groups=_groups(db, f, group_by),
                       entries=entries[:limit], entries_truncated=len(entries) > limit)


# --- routes -----------------------------------------------------------------------------------

FromQ = Annotated[dt.date | None, Query(alias="from", description="First day (UTC), default 29 days before `to`.")]
ToQ = Annotated[dt.date | None, Query(alias="to", description="Last day (UTC, inclusive), default today.")]
LimitQ = Annotated[int, Query(ge=0, le=MAX_ENTRIES, description="How many entries to return.")]


@router.get("/spend", response_model=SpendReport, response_model_by_alias=True)
def spend(auth: ViewAll, db: DBDep, date_from: FromQ = None, date_to: ToQ = None,
          group_by: GroupBy | None = None, project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None,
          model: str | None = None, limit: LimitQ = 200) -> SpendReport:
    """Workspace spend for a date range, grouped by person, project or model, with the entries.
    Group totals add up to the total. A solo workspace defaults to (and offers only) project and model."""
    return report(db, auth, date_from=date_from, date_to=date_to, group_by=group_by or "project",
                  project_id=project_id, user_id=user_id, model=model, limit=limit)


@router.get("/spend.csv", response_class=StreamingResponse,
            responses={200: {"content": {"text/csv": {}}, "description": "One row per entry, with a header row."}})
def spend_csv(auth: ViewAll, db: DBDep, date_from: FromQ = None, date_to: ToQ = None,
              project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None, model: str | None = None):
    """The entries of a spend report, with the same filters, as CSV."""
    frm, to = _range(date_from, date_to)
    rows = _entries(db, _filters(frm, to, project_id, user_id, model), None)

    def lines():
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(CSV_COLUMNS)
        for i, e in enumerate(rows):
            w.writerow([e.at.isoformat(), _cell(e.person), _cell(e.project), _cell(e.source),
                        _cell(e.provider), _cell(e.model),
                        f"{Decimal(str(e.cost_usd)):.6f}", f"{e.gpu_seconds:g}", "true" if e.ok else "false",
                        _cell(e.ref)])
            if i % 500 == 0:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    name = f"spend-{frm.isoformat()}-to-{to.isoformat()}.csv"
    return StreamingResponse(lines(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/me/usage", response_model=SpendReport, response_model_by_alias=True)
def my_usage(auth: ViewOwn, db: DBDep, date_from: FromQ = None, date_to: ToQ = None,
             group_by: Literal["project", "model"] = "project", limit: LimitQ = 200) -> SpendReport:
    """The signed-in person's own usage only, grouped by project or model."""
    r = report(db, auth, date_from=date_from, date_to=date_to, group_by=group_by, user_id=auth.user.id, limit=limit)
    r.groupings = ["project", "model"]
    return r
