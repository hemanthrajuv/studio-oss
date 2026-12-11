# SPDX-License-Identifier: AGPL-3.0-or-later
"""Delivery routes (delivery spec; design, "Delivery", "Endpoints").

GET   /delivery-presets                       signed in       built-ins with the company's own over them
POST  /delivery-presets                       delivery.presets  a company preset (a built-in's key overrides it)
PATCH /delivery-presets/{key}                 delivery.presets
GET   /projects/{id}/deliveries               projects.view
POST  /projects/{id}/deliveries               delivery.manage  render one version to several presets
GET   /deliveries/{id}                        projects.view   outputs, measurements, checklist, newer-cut flag
POST  /deliveries/{id}/checks/{key}           delivery.manage  tick or untick a manual item
POST  /deliveries/{id}/done                   delivery.manage  mark delivered (a reason when items are open)
GET   /deliveries/{id}/captions               projects.view   caption lines (edited, else from voice clips)
PUT   /deliveries/{id}/captions               delivery.manage
GET   /deliveries/{id}/captions.srt|.vtt      projects.view
POST  /timelines/{id}/otio                    delivery.manage  `edit.otio` job (optionally zipped with media)
POST  /delivery-outputs/{id}/client-review    delivery.manage  team workspaces only: a client-review round

Guests (clients, outside reviewers) do not see deliveries: they get delivered work through client review.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from studio.delivery import captions as caps
from studio.delivery import checklist, presets
from studio.deps import Auth, AuthDep, DBDep, load_project, not_found, require
from studio.edit import doc, guests, perms, render, timelines
from studio.edit.models import Delivery, DeliveryCheckItem, DeliveryOutput, DeliveryPreset, Render
from studio.edit.render_routes import RenderOut, render_out
from studio.edit.routes import load_timeline
from studio.jobs import queue
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["delivery"])

Presets = Annotated[Auth, Depends(require(perms.DELIVERY_PRESETS, project_param=None))]
View = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
Manage = Annotated[Auth, Depends(require(perms.DELIVERY_MANAGE))]
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemManage = Annotated[Auth, Depends(require(perms.DELIVERY_MANAGE, project_param=None, project_from_item=True))]

KEY = r"^[a-z0-9][a-z0-9_]{1,39}$"
MAX_OUTPUTS = 8


# --- presets -----------------------------------------------------------------------------------------------

class PresetOut(BaseModel):
    key: str
    name: str
    settings: dict[str, Any]
    builtin: bool


class PresetIn(BaseModel):
    key: str = Field(pattern=KEY)
    name: str = Field(min_length=1, max_length=120)
    settings: presets.PresetSettings


class PresetPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    settings: presets.PresetSettings | None = None


@router.get("/delivery-presets")
def list_presets(auth: AuthDep, db: DBDep) -> list[PresetOut]:
    return [PresetOut(**p) for p in presets.all_for_company(db)]


@router.post("/delivery-presets", status_code=status.HTTP_201_CREATED)
def create_preset(body: PresetIn, auth: Presets, db: DBDep) -> PresetOut:
    if body.key in ("master",):
        raise ApiError(422, "reserved_key", "That key is reserved.")
    if db.scalar(select(DeliveryPreset.id).where(DeliveryPreset.key == body.key)) is not None:
        raise ApiError(409, "preset_exists", f"The company already has a preset {body.key!r}; change it instead.")
    p = DeliveryPreset(company_id=auth.company_id, key=body.key, name=body.name.strip(),
                       settings=presets.normalised(body.settings.model_dump(mode="json")), updated_by=auth.user_id)
    db.add(p)
    db.flush()
    return PresetOut(**presets.resolve(db, body.key))


@router.patch("/delivery-presets/{key}")
def update_preset(key: str, body: PresetPatch, auth: Presets, db: DBDep) -> PresetOut:
    p = db.scalar(select(DeliveryPreset).where(DeliveryPreset.key == key))
    if p is None:
        base = presets.builtin(key)
        if base is None:
            raise not_found("No such preset.")
        p = DeliveryPreset(company_id=auth.company_id, key=key, name=base["name"], settings=base["settings"])
        db.add(p)
    if body.name is not None:
        p.name = body.name.strip()
    if body.settings is not None:
        p.settings = presets.normalised(body.settings.model_dump(mode="json"))
    p.updated_by, p.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    db.flush()
    return PresetOut(**presets.resolve(db, key))


# --- deliveries ----------------------------------------------------------------------------------------------

class Reframe(BaseModel):
    mode: Literal["crop", "pad"] | None = None
    x_center: float = Field(0.5, ge=0, le=1)


class OutputIn(BaseModel):
    preset_key: str = Field(max_length=60)
    reframe: Reframe | None = None


class DeliveryIn(BaseModel):
    version: int | None = Field(None, ge=1, description="Timeline version; the latest when left out.")
    outputs: list[OutputIn] = Field(min_length=1, max_length=MAX_OUTPUTS)

    @field_validator("outputs")
    @classmethod
    def _unique(cls, v: list[OutputIn]) -> list[OutputIn]:
        keys = [o.preset_key for o in v]
        if len(set(keys)) != len(keys):
            raise ValueError("each preset once")
        return v


class ClientReview(BaseModel):
    deliverable_id: uuid.UUID
    rounds: int
    status: str


class OutputOut(BaseModel):
    id: uuid.UUID
    preset_key: str
    preset_name: str
    width: int | None
    height: int | None
    reframe: dict[str, Any]
    render: RenderOut | None
    client_review: ClientReview | None


class CheckItem(BaseModel):
    key: str
    kind: str
    label: str
    state: str
    detail: dict[str, Any]
    ticked_by: uuid.UUID | None = None
    ticked_at: dt.datetime | None = None


class DeliveryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    timeline_id: uuid.UUID
    version: int
    state: str
    newer_cut: bool
    latest_version: int
    outputs: list[OutputOut]
    checklist: list[CheckItem]
    open_items: list[str]
    team: bool
    done_at: dt.datetime | None
    done_by: uuid.UUID | None
    override_reason: str | None
    created_at: dt.datetime


def _team(db, project) -> bool:
    from studio.people.team import team_mode
    return team_mode(db, project.org_id)


def _client_review(db, o: DeliveryOutput) -> ClientReview | None:
    if o.client_review_deliverable_id is None:
        return None
    from sqlalchemy import func

    from studio.review.clients import _status
    from studio.review.models import Deliverable, Round
    d = db.get(Deliverable, o.client_review_deliverable_id)
    if d is None:
        return None
    n = db.scalar(select(func.count()).select_from(Round).where(Round.deliverable_id == d.id)) or 0
    cur = db.get(Round, d.current_round_id) if d.current_round_id else None
    return ClientReview(deliverable_id=d.id, rounds=n, status=_status(cur))


def _caption_lines(db, d: Delivery, tl: doc.Timeline) -> list[caps.Caption]:
    s = caps.stored(d.captions)
    return s if s is not None else caps.from_timeline(db, tl)


def delivery_out(db, d: Delivery, project) -> DeliveryOut:
    from studio.edit.models import TimelineVersion
    outputs = list(db.scalars(select(DeliveryOutput).where(DeliveryOutput.delivery_id == d.id)
                              .order_by(DeliveryOutput.created_at, DeliveryOutput.preset_key)))
    renders = {r.id: r for r in db.scalars(select(Render).where(Render.id.in_([o.render_id for o in outputs
                                                                                 if o.render_id])))}
    tl = doc.parse(db.get(TimelineVersion, d.timeline_version_id).doc)
    team = _team(db, project)
    reviews = {o.id: _client_review(db, o) for o in outputs}
    approved = any(r is not None and r.status.startswith("approved") for r in reviews.values())
    items = checklist.compute(db, d, outputs, renders, tl, team, approved, len(_caption_lines(db, d, tl)))
    latest = timelines.latest(db, d.timeline_id)
    latest_n = latest.version if latest else d.version
    rs = [renders.get(o.render_id) for o in outputs]
    state = d.state if d.state == "done" else (
        "failed" if any(r is not None and r.state == "failed" for r in rs)
        else "ready" if rs and all(r is not None and r.state == "ready" for r in rs) else "rendering")
    outs = []
    for o in outputs:
        r = renders.get(o.render_id)
        out = ((r.settings or {}).get("output") or {}) if r else {}
        outs.append(OutputOut(id=o.id, preset_key=o.preset_key, preset_name=(o.preset or {}).get("name", o.preset_key),
                              width=out.get("width"), height=out.get("height"), reframe=o.reframe or {},
                              render=render_out(r) if r else None, client_review=reviews[o.id]))
    return DeliveryOut(id=d.id, project_id=d.project_id, timeline_id=d.timeline_id, version=d.version, state=state,
                       newer_cut=latest_n > d.version, latest_version=latest_n, outputs=outs,
                       checklist=[CheckItem(**i) for i in items], open_items=checklist.open_items(items), team=team,
                       done_at=d.done_at, done_by=d.done_by, override_reason=d.override_reason,
                       created_at=d.created_at)


def _no_guests(db, auth: Auth, project_id: uuid.UUID) -> None:
    if guests.is_guest(db, auth, project_id):
        raise not_found("Not found.")


def load_delivery(db, auth: Auth, delivery_id: uuid.UUID):
    d = db.get(Delivery, delivery_id)
    if d is None:
        raise not_found("No such delivery.")
    project = load_project(db, auth, d.project_id)
    _no_guests(db, auth, project.id)
    return d, project


@router.get("/projects/{project_id}/deliveries")
def list_deliveries(project_id: uuid.UUID, auth: View, db: DBDep) -> list[DeliveryOut]:
    project = load_project(db, auth, project_id)
    _no_guests(db, auth, project.id)
    rows = db.scalars(select(Delivery).where(Delivery.project_id == project.id)
                      .order_by(Delivery.created_at.desc()).limit(100))
    return [delivery_out(db, d, project) for d in rows]


@router.post("/projects/{project_id}/deliveries", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def create_delivery(project_id: uuid.UUID, body: DeliveryIn, auth: Manage, db: DBDep) -> DeliveryOut:
    project = load_project(db, auth, project_id)
    t = timelines.main_timeline(db, project, auth.user_id)
    latest = timelines.latest(db, t.id)
    n = body.version or (latest.version if latest else 0)
    v = timelines.version_row(db, t.id, n) if n else None
    if v is None:
        raise ApiError(422, "no_version", "There is no saved version to deliver yet." if not n
                       else f"There is no version {n}.")
    resolved = []
    for o in body.outputs:
        p = presets.resolve(db, o.preset_key)
        if p is None or o.preset_key == "master":
            raise ApiError(422, "unknown_preset", f"There is no delivery preset {o.preset_key!r}.")
        resolved.append((o, p))
    d = Delivery(company_id=project.company_id, project_id=project.id, timeline_id=t.id, timeline_version_id=v.id,
                 version=v.version, created_by=auth.user_id)
    db.add(d)
    db.flush()
    for o, p in resolved:
        reframe = o.reframe.model_dump(exclude_none=True) if o.reframe else {}
        r = render.start(db, auth, project, t, v, "delivery", preset_key=o.preset_key, reframe=reframe)
        db.add(DeliveryOutput(company_id=project.company_id, delivery_id=d.id, preset_key=o.preset_key, preset=p,
                              reframe=reframe, render_id=r.id))
    db.flush()
    activity.record(db, auth, project.id, "delivered", perms.DELIVERY, d.id,
                    f"{auth.user.name} started a delivery of timeline v{v.version} "
                    f"({', '.join(o.preset_key for o in body.outputs)})",
                    {"version": v.version, "presets": [o.preset_key for o in body.outputs]})
    return delivery_out(db, d, project)


@router.get("/deliveries/{delivery_id}")
def get_delivery(delivery_id: uuid.UUID, auth: ItemView, db: DBDep) -> DeliveryOut:
    d, project = load_delivery(db, auth, delivery_id)
    return delivery_out(db, d, project)


class TickIn(BaseModel):
    ticked: bool = True
    note: str = Field("", max_length=500)


@router.post("/deliveries/{delivery_id}/checks/{key}")
def tick(delivery_id: uuid.UUID, key: str, body: TickIn, auth: ItemManage, db: DBDep) -> DeliveryOut:
    d, project = load_delivery(db, auth, delivery_id)
    if key not in checklist.MANUAL or (key == "client_approved" and not _team(db, project)):
        raise ApiError(422, "not_manual", f"{key!r} is not an item a person ticks here.")
    if d.state == "done":
        raise ApiError(409, "delivered", "This delivery is already marked delivered.")
    row = db.scalar(select(DeliveryCheckItem).where(DeliveryCheckItem.delivery_id == d.id,
                                                    DeliveryCheckItem.key == key))
    if row is None:
        row = DeliveryCheckItem(company_id=d.company_id, delivery_id=d.id, key=key, kind="manual")
        db.add(row)
    row.state = "ticked" if body.ticked else "open"
    row.detail = {"note": body.note} if body.note else {}
    row.ticked_by = auth.user_id if body.ticked else None
    row.ticked_at = dt.datetime.now(dt.UTC) if body.ticked else None
    db.flush()
    return delivery_out(db, d, project)


class DoneIn(BaseModel):
    override_reason: str | None = Field(None, min_length=3, max_length=1000)


@router.post("/deliveries/{delivery_id}/done")
def mark_done(delivery_id: uuid.UUID, body: DoneIn, auth: ItemManage, db: DBDep) -> DeliveryOut:
    d, project = load_delivery(db, auth, delivery_id)
    if d.state == "done":
        raise ApiError(409, "delivered", "This delivery is already marked delivered.")
    out = delivery_out(db, d, project)
    if out.state in ("rendering", "failed"):
        raise ApiError(409, "not_rendered", "Every output must finish rendering first.")
    if out.open_items and not body.override_reason:
        raise ApiError(409, "items_open", "Some checklist items are open; give a reason to deliver anyway.",
                       open_items=out.open_items)
    snapshot = {c.key: c for c in db.scalars(select(DeliveryCheckItem).where(DeliveryCheckItem.delivery_id == d.id))}
    for i in out.checklist:  # keep what the checklist said at delivery
        if i.kind == "auto":
            row = snapshot.get(i.key) or DeliveryCheckItem(company_id=d.company_id, delivery_id=d.id, key=i.key,
                                                           kind="auto")
            row.state, row.detail = i.state, i.detail
            db.add(row)
    d.state, d.done_by, d.done_at = "done", auth.user_id, dt.datetime.now(dt.UTC)
    d.open_items = out.open_items
    d.override_reason = body.override_reason.strip() if out.open_items and body.override_reason else None
    db.flush()
    activity.record(db, auth, project.id, "marked_delivered", perms.DELIVERY, d.id,
                    f"{auth.user.name} marked timeline v{d.version} delivered"
                    + (f" with {len(out.open_items)} open item(s): {d.override_reason}" if out.open_items else ""),
                    {"version": d.version, "open_items": out.open_items, "override_reason": d.override_reason})
    return delivery_out(db, d, project)


# --- captions ------------------------------------------------------------------------------------------------

class CaptionsOut(BaseModel):
    edited: bool
    fps: list[int]
    lines: list[caps.Caption]


class CaptionsIn(BaseModel):
    lines: list[caps.Caption] = Field(max_length=caps.MAX_LINES)


def _version_doc(db, d: Delivery) -> doc.Timeline:
    from studio.edit.models import TimelineVersion
    return doc.parse(db.get(TimelineVersion, d.timeline_version_id).doc)


@router.get("/deliveries/{delivery_id}/captions")
def get_captions(delivery_id: uuid.UUID, auth: ItemView, db: DBDep) -> CaptionsOut:
    d, _ = load_delivery(db, auth, delivery_id)
    tl = _version_doc(db, d)
    return CaptionsOut(edited=d.captions is not None, fps=list(tl.fps), lines=_caption_lines(db, d, tl))


@router.put("/deliveries/{delivery_id}/captions")
def put_captions(delivery_id: uuid.UUID, body: CaptionsIn, auth: ItemManage, db: DBDep) -> CaptionsOut:
    d, _ = load_delivery(db, auth, delivery_id)
    tl = _version_doc(db, d)
    for i, c in enumerate(body.lines):
        if c.end_frame <= c.start_frame or c.end_frame > max(tl.length, 1):
            raise ApiError(422, "bad_caption", f"Caption {i + 1} must end after it starts and within the cut.",
                           index=i)
        if not caps.clean(c.text):
            raise ApiError(422, "bad_caption", f"Caption {i + 1} has no words.", index=i)
    lines = sorted(body.lines, key=lambda c: (c.start_frame, c.end_frame))
    d.captions = [c.model_dump() for c in lines]
    db.flush()
    return CaptionsOut(edited=True, fps=list(tl.fps), lines=lines)


@router.get("/deliveries/{delivery_id}/captions.{fmt}")
def export_captions(delivery_id: uuid.UUID, fmt: Literal["srt", "vtt"], auth: ItemView, db: DBDep) -> Response:
    d, _ = load_delivery(db, auth, delivery_id)
    tl = _version_doc(db, d)
    lines = _caption_lines(db, d, tl)
    body = caps.srt(lines, tl.fps) if fmt == "srt" else caps.vtt(lines, tl.fps)
    ctype = "application/x-subrip" if fmt == "srt" else "text/vtt"
    return Response(body, media_type=f"{ctype}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="timeline-v{d.version}.{fmt}"'})


# --- OTIO ----------------------------------------------------------------------------------------------------

class OtioIn(BaseModel):
    version: int | None = Field(None, ge=1)
    with_media: bool = False


class OtioStarted(BaseModel):
    job_id: uuid.UUID
    version: int


@router.post("/timelines/{timeline_id}/otio", status_code=status.HTTP_202_ACCEPTED)
def export_otio(timeline_id: uuid.UUID, body: OtioIn, auth: ItemManage, db: DBDep) -> OtioStarted:
    from studio.delivery import otio_export
    t, project = load_timeline(db, auth, timeline_id)
    latest = timelines.latest(db, t.id)
    n = body.version or (latest.version if latest else 0)
    if not n or timelines.version_row(db, t.id, n) is None:
        raise ApiError(422, "no_version", "There is no saved version to export yet." if not n
                       else f"There is no version {n}.")
    job = queue.enqueue(db, project.company_id, otio_export.KIND,
                        {"timeline_id": str(t.id), "version": n, "with_media": body.with_media},
                        project_id=project.id, created_by=auth.user_id, max_attempts=1)
    return OtioStarted(job_id=job.id, version=n)


# --- client review ---------------------------------------------------------------------------------------------

class ClientReviewIn(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)


@router.post("/delivery-outputs/{output_id}/client-review", status_code=status.HTTP_201_CREATED)
def send_to_client_review(output_id: uuid.UUID, body: ClientReviewIn, auth: ItemManage, db: DBDep) -> OutputOut:
    from studio.review import clients
    from studio.review.models import Deliverable
    o = db.get(DeliveryOutput, output_id)
    if o is None:
        raise not_found("No such output.")
    d, project = load_delivery(db, auth, o.delivery_id)
    if not _team(db, project):
        raise ApiError(403, "team_only", "Client review is for team workspaces.")
    r = db.get(Render, o.render_id) if o.render_id else None
    if r is None or r.state != "ready" or r.asset_id is None:
        raise ApiError(409, "not_rendered", "This output has not finished rendering.")
    items = clients._items(db, auth, project, [clients.ItemRef(kind="render", id=r.id)])
    if o.client_review_deliverable_id is not None and (dv := db.get(Deliverable, o.client_review_deliverable_id)):
        clients._open_round(db, auth, dv, items)
        verb = "sent a new round of"
    else:
        name = (o.preset or {}).get("name", o.preset_key)
        dv = Deliverable(company_id=project.company_id, project_id=project.id,
                         title=(body.title or f"Timeline v{d.version} · {name}").strip(), created_by=auth.user_id)
        db.add(dv)
        db.flush()
        clients._open_round(db, auth, dv, items)
        o.client_review_deliverable_id = dv.id
        verb = "sent for client review"
    db.flush()
    activity.record(db, auth, project.id, "client_review", perms.DELIVERY, d.id,
                    f"{auth.user.name} {verb} {o.preset_key} of timeline v{d.version}",
                    {"output_id": str(o.id), "deliverable_id": str(dv.id)})
    out = delivery_out(db, d, project)
    return next(x for x in out.outputs if x.id == o.id)


# --- renders as review subjects --------------------------------------------------------------------------------

def register_render_subject() -> None:
    """Renders are review subjects (kind `render`) so an output can go to client review."""
    from studio.review import subjects

    def load(db, i: uuid.UUID):
        r = db.get(Render, i)
        if r is None:
            return None
        frames = r.duration_frames
        fps = ((r.settings or {}).get("output") or {}).get("fps") or [24, 1]
        label = f"Timeline v{r.version} · {((r.settings or {}).get('preset') or {}).get('name', r.preset_key)}"
        return subjects.Subject(kind="render", id=r.id, project_id=r.project_id, shot_id=None, media_id=r.asset_id,
                                label=label, state=r.state, fps=fps[0] / fps[1],
                                duration=frames * fps[1] / fps[0] if frames else None,
                                lineage={"timeline_id": str(r.timeline_id), "version": r.version,
                                         "preset": r.preset_key},
                                created_at=r.created_at, is_video=True)

    def can_see(db, auth, s) -> bool:
        if not guests.is_guest(db, auth, s.project_id):
            return True
        r = db.get(Render, s.id)
        return r is not None and guests.render_visible(db, auth, s.project_id, r.clips or [])

    subjects.register("render", load, can_see)
