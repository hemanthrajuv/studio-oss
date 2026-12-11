# SPDX-License-Identifier: AGPL-3.0-or-later
"""Batch edit and region edit routes (takes-and-edits design, "Endpoints").

POST /projects/{id}/batch-edits/quote         generation.run   one instruction on several keyframes
GET  /batch-edits/{id}                        projects.view    each original with its edit (before and after)
POST /batch-edits/{id}/retry/quote            generation.run   quote one failed item again, alone
GET  /takes/{id}/region-edit                  projects.view    whether region edit is offered, and why not
POST /takes/{id}/region-edit/quote            generation.run   one region edit (mask and/or time range)
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import perms as gen_perms
from studio.generation.keyframe_routes import KeyframeOut, k_out
from studio.generation.models import Keyframe
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.projects import activity
from studio.takes import batch, perms, region
from studio.takes.models import BatchEdit, Take

router = APIRouter(tags=["edits"])

Run = Annotated[Auth, Depends(require(perms.GENERATION_RUN))]
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]


class BatchIn(BaseModel):
    keyframe_ids: list[uuid.UUID] = Field(min_length=1, max_length=batch.MAX_ITEMS)
    instruction: str = Field(min_length=1, max_length=2000, description="What to change, e.g. "
                                                                        "\"add the Viola logo on the jacket\".")
    model_id: str | None = Field(None, description="Leave out to use the project's image edit model.")
    via: str = "app"


class RetryIn(BaseModel):
    keyframe_id: uuid.UUID = Field(description="The failed edit (not the original).")
    via: str = "app"


class BatchItem(BaseModel):
    original: KeyframeOut
    edit: KeyframeOut | None


class BatchOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    instruction: str
    prompt_sent: str
    model_id: str
    quote_id: uuid.UUID | None
    item_count: int
    done: int
    failed: int
    items: list[BatchItem]
    created_at: dt.datetime


class BatchQuoted(BaseModel):
    quote: QuoteOut
    batch: BatchOut
    started: bool


class RegionIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    mask_media_id: uuid.UUID | None = Field(None, description="A PNG mask drawn on a frame, uploaded as media.")
    t0: float | None = Field(None, ge=0)
    t1: float | None = Field(None, gt=0)
    via: str = "app"


class RegionAvailability(BaseModel):
    available: bool
    reason: str | None
    model_id: str | None
    flags: dict[str, Any] | None
    capable_models: list[str]


class EditQuoteStarted(BaseModel):
    quote: QuoteOut
    started: bool


def batch_out(db, auth: Auth, b: BatchEdit) -> BatchOut:
    rows = [r for r in batch.items(db, b) if r["original"] is not None]
    seen = batch.visible_ids(db, auth, b.project_id, [r["original"] for r in rows])
    rows = [r for r in rows if r["original"].id in seen]  # a client sees only items of shots shared with them
    items = [BatchItem(original=k_out(r["original"]), edit=k_out(r["edit"]) if r["edit"] else None)
             for r in rows]
    done = sum(1 for i in items if i.edit and i.edit.state == "ready")
    failed = sum(1 for i in items if i.edit and i.edit.state in ("failed", "cancelled"))
    return BatchOut(id=b.id, project_id=b.project_id, instruction=b.instruction,
                    prompt_sent=batch.wording(b.instruction), model_id=b.model_id, quote_id=b.quote_id,
                    item_count=len(items), done=done, failed=failed, items=items, created_at=b.created_at)


def _batch(db, auth: Auth, batch_id: uuid.UUID):
    b = db.get(BatchEdit, batch_id)
    if b is None:
        raise not_found("No such batch edit.")
    project = load_project(db, auth, b.project_id)
    return b, project


@router.post("/projects/{project_id}/batch-edits/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_batch(project_id: uuid.UUID, body: BatchIn, auth: Run, db: DBDep) -> BatchQuoted:
    project = load_project(db, auth, project_id)
    q, b = batch.quote_batch(db, auth, project, body.keyframe_ids, body.instruction, model_id=body.model_id,
                             via=via_of(auth, body.via))
    n = b.item_count
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to edit {n} keyframe{'s' if n != 1 else ''}: {b.instruction[:80]}",
                    {"batch_edit_id": str(b.id), "item_count": n, "total_usd": str(q.total_usd)})
    return BatchQuoted(quote=quote_out(db, auth, q), batch=batch_out(db, auth, b), started=q.state == "accepted")


@router.get("/batch-edits/{batch_id}")
def get_batch(batch_id: uuid.UUID, auth: ItemView, db: DBDep) -> BatchOut:
    b, _ = _batch(db, auth, batch_id)
    return batch_out(db, auth, b)


@router.post("/batch-edits/{batch_id}/retry/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_retry(batch_id: uuid.UUID, body: RetryIn, auth: ItemRun, db: DBDep) -> EditQuoteStarted:
    b, project = _batch(db, auth, batch_id)
    k = db.get(Keyframe, body.keyframe_id)
    if k is None or k.project_id != project.id:
        raise not_found("No such keyframe.")
    q = batch.quote_retry(db, auth, project, b, k, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to retry one edit of a batch ({b.instruction[:60]})",
                    {"batch_edit_id": str(b.id), "keyframe_id": str(k.id)})
    return EditQuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")


def _take(db, auth: Auth, take_id: uuid.UUID):
    from studio.preproduction.shots import load_shot
    t = db.get(Take, take_id)
    if t is None:
        raise not_found("No such take.")
    project = load_project(db, auth, t.project_id)
    return t, load_shot(db, auth, t.shot_id), project


@router.get("/takes/{take_id}/region-edit")
def region_availability(take_id: uuid.UUID, auth: ItemView, db: DBDep, mask: bool = False,
                        time_range: bool = False) -> RegionAvailability:
    """Whether the region edit tool is enabled for this take (for an area, a time range, or either)."""
    _t, _shot, project = _take(db, auth, take_id)
    kinds = (["mask"] if mask else []) + (["time_range"] if time_range else [])
    a = region.availability(db, auth.company_id, project.id, kinds)
    return RegionAvailability(available=a["available"], reason=a["reason"], model_id=a["model_id"],
                              flags=a["flags"], capable_models=a["capable_models"])


@router.post("/takes/{take_id}/region-edit/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_region(take_id: uuid.UUID, body: RegionIn, auth: ItemRun, db: DBDep) -> EditQuoteStarted:
    t, shot, project = _take(db, auth, take_id)
    q = region.quote_region(db, auth, project, shot, t, instruction=body.instruction,
                            mask_media_id=body.mask_media_id, t0=body.t0, t1=body.t1, via=via_of(auth, body.via))
    span = f" from {body.t0:g}–{body.t1:g} s" if body.t0 is not None else ""
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked for a region edit of {shot.code} take {t.n}{t.slot or ''}{span}",
                    {"take_id": str(t.id), "t0": body.t0, "t1": body.t1})
    return EditQuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")
