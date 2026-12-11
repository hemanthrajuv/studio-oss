# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reference routes: list and review findings, add pictures by hand (upload, paste, link), link them to
assets and shots (the moodboard is what has no asset link), research (again, with a steer), and the
Gate D status."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.people import shares
from studio.projects import activity
from studio.references import service
from studio.references.models import Reference, ReferenceLink
from studio.references.registrations import REFERENCE
from studio.schemas import JobOut

router = APIRouter(tags=["references"])

View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("content.edit"))]
ItemEdit = Annotated[Auth, Depends(require("content.edit", project_param=None, project_from_item=True))]


class LinkOut(BaseModel):
    target_kind: str
    target_id: uuid.UUID


class ReferenceOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    media_id: uuid.UUID | None
    status: str
    origin: str
    source_page_url: str | None
    image_url: str | None
    title: str
    take: str
    note: str
    tags: list[str]
    research_run_id: uuid.UUID | None
    links: list[LinkOut]
    on_moodboard: bool


def ref_out(r: Reference, links: list[ReferenceLink]) -> ReferenceOut:
    return ReferenceOut(id=r.id, project_id=r.project_id, media_id=r.media_id, status=r.status, origin=r.origin,
                        source_page_url=r.source_page_url, image_url=r.image_url, title=r.title, take=r.take,
                        note=r.note, tags=list(r.tags or []), research_run_id=r.research_run_id,
                        links=[LinkOut(target_kind=x.target_kind, target_id=x.target_id) for x in links],
                        on_moodboard=not any(x.target_kind == "asset" for x in links))


def _load_ref(db: DB, auth: Auth, ref_id: uuid.UUID):
    r = db.get(Reference, ref_id)
    if r is None:
        raise not_found("No such reference.")
    project = load_project(db, auth, r.project_id)
    if not shares.can_see(db, auth, project.id, REFERENCE, r.id):
        raise not_found("No such reference.")
    return r, project


def _one(db: DB, r: Reference) -> ReferenceOut:
    return ref_out(r, service.links_of(db, [r.id])[r.id])


@router.get("/projects/{project_id}/references", response_model=list[ReferenceOut])
def list_references(project_id: uuid.UUID, auth: View, db: DBDep,
                    status_: Annotated[Literal["proposed", "kept", "skipped"] | None, Query(alias="status")] = None,
                    asset_id: uuid.UUID | None = None, shot_id: uuid.UUID | None = None,
                    board: bool = False) -> list[ReferenceOut]:
    """References of the project, oldest first. `asset_id`/`shot_id` filter by link; `board=true` gives
    the moodboard (no asset link)."""
    project = load_project(db, auth, project_id)
    q = select(Reference).where(Reference.project_id == project.id)
    if status_:
        q = q.where(Reference.status == status_)
    for kind, target in (("asset", asset_id), ("shot", shot_id)):
        if target is not None:
            q = q.where(Reference.id.in_(select(ReferenceLink.reference_id).where(
                ReferenceLink.target_kind == kind, ReferenceLink.target_id == target)))
    if board:
        q = q.where(Reference.id.not_in(select(ReferenceLink.reference_id).where(ReferenceLink.target_kind == "asset")))
    rows = list(db.scalars(q.order_by(Reference.created_at, Reference.id)))
    ok = shares.visible(db, auth, project.id, REFERENCE, [r.id for r in rows])
    rows = [r for r in rows if r.id in ok]
    links = service.links_of(db, [r.id for r in rows])
    return [ref_out(r, links[r.id]) for r in rows]


class ReferenceIn(BaseModel):
    origin: Literal["upload", "paste", "link"]
    media_id: uuid.UUID | None = None
    url: str | None = Field(default=None, max_length=2000)
    asset_id: uuid.UUID | None = None
    title: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=2000)
    take: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=20)


@router.post("/projects/{project_id}/references", status_code=status.HTTP_201_CREATED, response_model=ReferenceOut)
@activity.logged
def add_reference(project_id: uuid.UUID, body: ReferenceIn, auth: Edit, db: DBDep) -> ReferenceOut:
    """Add a picture by hand, kept: an uploaded or pasted picture (`media_id`), or a link fetched under
    the safe-fetch rules (`url`). With `asset_id` it belongs to that asset, otherwise to the moodboard."""
    project = load_project(db, auth, project_id)
    target = service.check_target(db, project, "asset", body.asset_id) if body.asset_id else "the moodboard"
    if body.origin == "link":
        if not body.url:
            raise service._err(422, "invalid", "Give the picture's link.")
        media = service.fetch_link(db, project, body.url, auth.user.id)
        src = body.url
    else:
        if body.media_id is None:
            raise service._err(422, "invalid", "Upload or paste the picture first (media_id).")
        media = service.media_for(db, project, body.media_id)
        src = None
    r = service.add_reference(db, project, media_id=media.id, origin=body.origin, status_="kept", by=auth.user.id,
                              asset_id=body.asset_id, title=body.title or media.filename, take=body.take,
                              note=body.note, tags=body.tags, source_page_url=src, image_url=src)
    activity.record(db, auth, project.id, "added", REFERENCE, r.id,
                    f"{auth.user.name} added a picture to {target}", {"origin": body.origin})
    return _one(db, r)


class ReferencePatch(BaseModel):
    status: Literal["proposed", "kept", "skipped"] | None = None
    title: str | None = Field(default=None, max_length=300)
    take: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = Field(default=None, max_length=20)


@router.patch("/references/{reference_id}", response_model=ReferenceOut)
def edit_reference(reference_id: uuid.UUID, body: ReferencePatch, auth: ItemEdit, db: DBDep) -> ReferenceOut:
    """Keep or skip a finding (a decision can change later), or edit its title, take, note and tags."""
    r, project = _load_ref(db, auth, reference_id)
    changed = []
    for field in ("status", "title", "take", "note"):
        value = getattr(body, field)
        if value is not None and value != getattr(r, field):
            setattr(r, field, value)
            changed.append(field)
    if body.tags is not None:
        tags = service.clean_tags(body.tags)
        if tags != list(r.tags or []):
            r.tags = tags
            changed.append("tags")
    if changed:
        service.touch(r)
        verb = {"kept": "kept", "skipped": "skipped"}.get(body.status or "", "updated") if "status" in changed else "updated"
        activity.record(db, auth, project.id, verb, REFERENCE, r.id,
                        f"{auth.user.name} {verb} {r.title or 'a reference picture'}", {"changed": changed})
    db.flush()
    return _one(db, r)


class LinkIn(BaseModel):
    target_kind: Literal["asset", "shot"]
    target_id: uuid.UUID


@router.post("/references/{reference_id}/links", response_model=ReferenceOut)
def add_link(reference_id: uuid.UUID, body: LinkIn, auth: ItemEdit, db: DBDep) -> ReferenceOut:
    """Attach a reference to an asset, or pin it to a shot."""
    r, project = _load_ref(db, auth, reference_id)
    name = service.check_target(db, project, body.target_kind, body.target_id)
    if service.link(db, r, body.target_kind, body.target_id, auth.user.id):
        verb = "pinned" if body.target_kind == "shot" else "linked"
        activity.record(db, auth, project.id, verb, REFERENCE, r.id,
                        f"{auth.user.name} {verb} {r.title or 'a reference picture'} to {name}",
                        {"target_kind": body.target_kind, "target_id": str(body.target_id)})
    return _one(db, r)


@router.delete("/references/{reference_id}/links", response_model=ReferenceOut)
def remove_link(reference_id: uuid.UUID, target_kind: Literal["asset", "shot"], target_id: uuid.UUID,
                auth: ItemEdit, db: DBDep) -> ReferenceOut:
    r, project = _load_ref(db, auth, reference_id)
    if service.unlink(db, r, target_kind, target_id):
        activity.record(db, auth, project.id, "unlinked", REFERENCE, r.id,
                        f"{auth.user.name} unlinked {r.title or 'a reference picture'}",
                        {"target_kind": target_kind, "target_id": str(target_id)})
    return _one(db, r)


# ---------------------------------------------------------------- research

class ResearchIn(BaseModel):
    asset_id: uuid.UUID
    steer: str = Field(default="", max_length=2000)


class RunOut(BaseModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    steer: str
    state: str
    job_id: uuid.UUID | None
    proposed: int
    refused: list[dict]
    error: str | None


def run_out(r) -> RunOut:
    return RunOut(id=r.id, asset_id=r.asset_id, steer=r.steer, state=r.state, job_id=r.job_id,
                  proposed=r.proposed or 0, refused=list(r.refused or []), error=r.error)


class ResearchStarted(BaseModel):
    run: RunOut
    job: JobOut


@router.post("/projects/{project_id}/research", status_code=status.HTTP_202_ACCEPTED, response_model=ResearchStarted)
@activity.logged
def start_research(project_id: uuid.UUID, body: ResearchIn, auth: Edit, db: DBDep) -> ResearchStarted:
    """Research an asset (again), with an optional steer. Earlier findings and decisions stay."""
    from studio.db.models import Job
    project = load_project(db, auth, project_id)
    asset = service.load_asset(db, project, body.asset_id)
    run = service.start(db, project, asset, body.steer, auth.user.id)
    if run is None:
        raise service._err(status.HTTP_409_CONFLICT, "research_running",
                           f"Research for {service.asset_title(asset)} is already running.")
    activity.record(db, auth, project.id, "started", "library_asset", asset.id,
                    f"{auth.user.name} started research for {service.asset_title(asset)}",
                    {"run_id": str(run.id), "steer": run.steer})
    return ResearchStarted(run=run_out(run), job=JobOut.model_validate(db.get(Job, run.job_id)))


@router.get("/projects/{project_id}/research/estimate")
def estimate_research(project_id: uuid.UUID, asset_id: uuid.UUID, auth: Edit, db: DBDep,
                      steer: str = "") -> dict:
    """What a research run for this asset is expected to cost: {cost_usd, included, model, input_chars}."""
    from studio.llm.estimate import estimate as llm_estimate
    from studio.writing import quote
    project = load_project(db, auth, project_id)
    asset = service.load_asset(db, project, asset_id)
    p = service.research_prompt(db, project, asset, steer[:2000])
    return llm_estimate(service.JOB, quote.writing_model(), p.input_chars).as_dict()


@router.get("/projects/{project_id}/research", response_model=list[RunOut])
def list_research(project_id: uuid.UUID, auth: View, db: DBDep, asset_id: uuid.UUID | None = None) -> list[RunOut]:
    """Research runs, newest first, with what each proposed and refused."""
    project = load_project(db, auth, project_id)
    return [run_out(r) for r in service.runs(db, project.id, asset_id)]


# ---------------------------------------------------------------- Gate D

class GateDOut(BaseModel):
    ready: bool
    pictures_to_review: int
    facts_to_review: int
    to_review: int
    missing: list[dict]
    lines: list[str]


@router.get("/projects/{project_id}/gates/references", response_model=GateDOut)
def gate_references(project_id: uuid.UUID, auth: View, db: DBDep) -> GateDOut:
    from studio.references import gate
    project = load_project(db, auth, project_id)
    s = gate.references_status(db, project)
    return GateDOut(**s.as_dict())
