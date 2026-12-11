# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pre-production cards: one per character, location and prop of the approved breakdown, one per scene
and one music brief, drafted one at a time in a suggested order.

Cards are development-stages `work_items` of kind `card`, key `<kind>:<slug>`, upstream the breakdown
item, so versions, notes, approval and "needs a look" (a card written from a breakdown version that
is no longer the approved one) come from that engine. Character, location and prop cards hang off
their library asset (`library_assets.card_item_id`): a reused company asset brings its card along.

The suggested order is computed on read: tracked cast, other cast, locations, props, scenes in story
order, music last.
"""
from __future__ import annotations

import dataclasses
import re
import types
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Job, Project
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.people import shares
from studio.people.item_types import ITEM_TYPES, register_item_type
from studio.preproduction import library
from studio.preproduction.briefs import cards as brief
from studio.preproduction.models import BreakdownElement, LibraryAsset
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.schemas import JobOut
from studio.writing import docs, quote, service, snapshots
from studio.writing.models import WorkItem, WorkVersion

router = APIRouter(tags=["cards"])

CARD = "card"
CARD_VERSION = "card_version"
JOB = "preproduction.card"
MUSIC_KEY = "music:score"
ASSET_KINDS = library.KINDS
RANK = {"tracked": 0, "character": 1, "location": 2, "prop": 3, "scene": 4, "music": 5}

View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("content.edit"))]


# ---------------------------------------------------------------- registrations

def _card_version_exists(db: DB, project_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    return db.scalar(select(WorkVersion.id).join(WorkItem, WorkItem.id == WorkVersion.item_id).where(
        WorkVersion.id == item_id, WorkItem.kind == CARD,
        WorkVersion.project_id == project_id)) is not None


def _card_version_links(db: DB, project, ids):
    rows = db.execute(select(WorkVersion, WorkItem).join(WorkItem, WorkItem.id == WorkVersion.item_id).where(
        WorkVersion.id.in_(library_uuids(ids)))).all()
    return {str(v.id): (f"{it.title} card v{v.n}", f"/p/{project.id}/cards/{it.key}?v={v.id}", False)
            for v, it in rows}


def library_uuids(ids) -> list[uuid.UUID]:
    from studio.preproduction.registrations import uuids
    return uuids(ids)


if CARD_VERSION not in ITEM_TYPES:
    register_item_type(CARD_VERSION, _card_version_exists)
try:
    activity.register_link(CARD_VERSION, _card_version_links)
except ValueError:
    pass
service.VERSION_ITEM_TYPE.setdefault(CARD, CARD_VERSION)  # development-stages routes (approve, notes)


# ---------------------------------------------------------------- the breakdown

def breakdown_item(db: DB, project_id: uuid.UUID) -> WorkItem | None:
    return db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == "breakdown",
                                            WorkItem.key == ""))


def approved_breakdown(db: DB, project_id: uuid.UUID) -> tuple[WorkItem, WorkVersion]:
    it = breakdown_item(db, project_id)
    if it is None or it.approved_version_id is None:
        raise ApiError(status.HTTP_409_CONFLICT, "breakdown_not_approved", "Approve the breakdown first.")
    return it, db.get(WorkVersion, it.approved_version_id)


def elements(db: DB, project_id: uuid.UUID, up_to: int | None = None) -> list[BreakdownElement]:
    """Live breakdown elements; with `up_to`, only those already in breakdown version `up_to`."""
    rows = db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == project_id,
                                                     BreakdownElement.removed.is_(False))
                      .order_by(BreakdownElement.position, BreakdownElement.key)).all()
    if up_to is not None:
        rows = [e for e in rows if e.first_version is None or e.first_version <= up_to]
    return list(rows)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:80] or "x"


def element_name(el: BreakdownElement) -> str:
    return str(el.data.get("name") or el.key)


def scene_title(el: BreakdownElement) -> str:
    d = el.data
    return f"Scene {d.get('id') or el.key}" + (f" — {d['title']}" if d.get("title") else "")


def kind_of(it: WorkItem) -> str:
    return it.key.split(":", 1)[0]


# ---------------------------------------------------------------- setup

def _ensure(db: DB, project: Project, key: str, title: str, upstream: WorkItem) -> tuple[WorkItem, bool]:
    it = db.scalar(select(WorkItem).where(WorkItem.project_id == project.id, WorkItem.kind == CARD,
                                          WorkItem.key == key))
    if it is not None:
        return it, False
    return docs.ensure_item(db, project.company_id, project.id, CARD, title, upstream, key=key), True


def _asset_for(db: DB, project: Project, el: BreakdownElement, by: uuid.UUID | None) -> tuple[LibraryAsset, bool]:
    """The element's library asset, creating a project asset for an unmatched element."""
    asset = db.get(LibraryAsset, el.asset_id) if el.asset_id else None
    created = False
    if asset is None:
        name = element_name(el)
        asset = library.find_named(db, project.id, el.kind, name)
        if asset is None:
            asset = library.create_asset(db, project.company_id, el.kind, name, project_id=project.id, by=by)
            created = True
        el.asset_id = asset.id
    library.use_in_project(db, project, asset, by)
    return asset, created


def setup(db: DB, auth: Auth, project: Project) -> dict:
    """Create the cards the approved breakdown calls for that do not exist yet (idempotent)."""
    bd_item, bd_v = approved_breakdown(db, project.id)
    new_cards: list[WorkItem] = []
    new_assets: list[LibraryAsset] = []
    for el in elements(db, project.id, bd_v.n):
        if el.kind in ASSET_KINDS:
            asset, made = _asset_for(db, project, el, auth.user.id)
            if made:
                new_assets.append(asset)
            if asset.card_item_id is not None:
                continue
            it, new = _ensure(db, project, f"{el.kind}:{slug(library.display_name(asset))}",
                              library.display_name(asset), bd_item)
            asset.card_item_id = it.id
        elif el.kind == "scene":
            it, new = _ensure(db, project, f"scene:{el.key}", scene_title(el), bd_item)
        else:
            continue
        if new:
            new_cards.append(it)
    it, new = _ensure(db, project, MUSIC_KEY, "Music", bd_item)
    if new:
        new_cards.append(it)
    db.flush()
    return {"created": [c.key for c in new_cards], "assets_created": [str(a.id) for a in new_assets]}


# ---------------------------------------------------------------- the list in suggested order

@dataclasses.dataclass
class Row:
    item: WorkItem
    kind: str
    rank: int
    position: int
    element: BreakdownElement | None = None
    asset: LibraryAsset | None = None


def running_cards(db: DB, project_id: uuid.UUID) -> set[str]:
    rows = db.execute(text("SELECT DISTINCT input->>'item_id' FROM jobs WHERE project_id = :p AND kind = :k "
                           "AND state IN ('queued', 'running')"), {"p": project_id, "k": JOB})
    return {r[0] for r in rows if r[0]}


def ordered(db: DB, project_id: uuid.UUID) -> list[Row]:
    """Every card of the project in suggested order (shared company cards included)."""
    items = {it.id: it for it in db.scalars(select(WorkItem).where(WorkItem.project_id == project_id,
                                                                   WorkItem.kind == CARD))}
    rows: list[Row] = []
    placed: set[uuid.UUID] = set()
    for el in elements(db, project_id):
        if el.kind in ASSET_KINDS and el.asset_id:
            asset = db.get(LibraryAsset, el.asset_id)
            it = db.get(WorkItem, asset.card_item_id) if asset and asset.card_item_id else None
            rank = RANK["tracked"] if el.kind == "character" and el.data.get("tracked") else RANK[el.kind]
            if it is not None and it.id not in placed:
                rows.append(Row(it, el.kind, rank, el.position, el, asset))
                placed.add(it.id)
        elif el.kind == "scene":
            it = next((i for i in items.values() if i.key == f"scene:{el.key}"), None)
            if it is not None and it.id not in placed:
                rows.append(Row(it, "scene", RANK["scene"], el.position, el))
                placed.add(it.id)
    for it in items.values():
        if it.id not in placed:  # music, and cards whose element was removed since
            k = kind_of(it)
            rows.append(Row(it, k, RANK["music"] if it.key == MUSIC_KEY else 6, 1 << 30))
    rows.sort(key=lambda r: (r.rank, r.position, r.item.key))
    return rows


class CardOut(BaseModel):
    key: str
    kind: str
    title: str
    item_id: uuid.UUID
    project_id: uuid.UUID
    shared: bool = Field(description="The card belongs to a company asset made in another project.")
    asset_id: uuid.UUID | None
    element_id: uuid.UUID | None
    status: str
    approved_version_id: uuid.UUID | None
    approved_n: int | None
    latest_version_id: uuid.UUID | None
    latest_n: int | None
    needs_a_look_reason: str | None
    next: bool


class CardsOut(BaseModel):
    breakdown_version_id: uuid.UUID | None
    cards: list[CardOut]
    next: str | None = Field(description="Key of the first card in suggested order with no approved version.")


def cards_out(db: DB, project: Project) -> CardsOut:
    running = running_cards(db, project.id)
    out: list[CardOut] = []
    next_key: str | None = None
    for r in ordered(db, project.id):
        it = r.item
        latest = docs.latest(db, it.id)
        approved = db.get(WorkVersion, it.approved_version_id) if it.approved_version_id else None
        is_next = next_key is None and approved is None
        if is_next:
            next_key = it.key
        out.append(CardOut(key=it.key, kind=r.kind, title=it.title, item_id=it.id, project_id=it.project_id,
                           shared=it.project_id != project.id, asset_id=r.asset.id if r.asset else None,
                           element_id=r.element.id if r.element else None, status=docs.status(db, it, running),
                           approved_version_id=approved.id if approved else None,
                           approved_n=approved.n if approved else None,
                           latest_version_id=latest.id if latest else None, latest_n=latest.n if latest else None,
                           needs_a_look_reason=docs.needs_a_look_reason(db, it, latest), next=is_next))
    bd = breakdown_item(db, project.id)
    return CardsOut(breakdown_version_id=bd.approved_version_id if bd else None, cards=out, next=next_key)


def load_card(db: DB, project: Project, key: str) -> Row:
    row = next((r for r in ordered(db, project.id) if r.item.key == key), None)
    if row is None:
        raise not_found("No such card.")
    return row


# ---------------------------------------------------------------- the drafting prompt

@dataclasses.dataclass
class Plan:
    kind: str
    schema: dict | None
    beat_ids: list[str]
    beats: dict[str, dict]           # beat id → effective breakdown data (stubs for missing plans)
    pictures: list[brief.Picture]
    lineage: dict


def _approved_body(db: DB, it: WorkItem | None) -> str:
    if it is None or it.approved_version_id is None:
        return ""
    return db.get(WorkVersion, it.approved_version_id).body


def scene_beats(db: DB, project_id: uuid.UUID, scene_key: str) -> list[BreakdownElement]:
    return list(db.scalars(select(BreakdownElement).where(
        BreakdownElement.project_id == project_id, BreakdownElement.kind == "beat",
        BreakdownElement.parent_key == scene_key, BreakdownElement.removed.is_(False))
        .order_by(BreakdownElement.position, BreakdownElement.key)))


def pictures_for(db: DB, asset: LibraryAsset | None) -> list[brief.Picture]:
    if asset is None:
        return []
    return [brief.Picture(media_id=str(p.media_id), note=p.note or p.title)
            for p in library.kept_pictures(db, asset.id) if p.media_id]


def card_prompt(db: DB, project: Project, row: Row, from_v: WorkVersion | None = None):
    """(Prompt, Plan) for drafting a card now, from approved material only."""
    it, kind = row.item, row.kind
    up = db.get(WorkItem, it.upstream_item_id) if it.upstream_item_id else breakdown_item(db, project.id)
    if up is None or up.approved_version_id is None:
        raise ApiError(status.HTTP_409_CONFLICT, "breakdown_not_approved", "Approve the breakdown first.")
    breakdown_text = _approved_body(db, up)
    script_item = db.scalar(select(WorkItem).where(WorkItem.project_id == up.project_id, WorkItem.kind == "script",
                                                   WorkItem.key == ""))
    script_text = _approved_body(db, script_item)
    related = []
    for r in ordered(db, project.id):
        if r.item.id != it.id and r.item.approved_version_id:
            related.append((r.item.title, _approved_body(db, r.item)))
    beat_ids: list[str] = []
    beats: dict[str, dict] = {}
    scene_id = None
    if kind == "scene":
        scene_key = it.key.split(":", 1)[1]
        scene_id = (row.element.data.get("id") if row.element else None) or scene_key
        for b in scene_beats(db, project.id, scene_key):
            bid = str(b.data.get("id") or b.key)
            beat_ids.append(bid)
            beats[bid] = b.data
        if not beat_ids and row.element:
            for b in row.element.data.get("beats", []) or []:
                beat_ids.append(str(b.get("id")))
                beats[str(b.get("id"))] = b
    pictures = pictures_for(db, row.asset) if kind in ASSET_KINDS else []
    notes = docs.open_notes(db, from_v.id) if from_v else []
    p = brief.card(service.film(db, project), kind, it.title, breakdown_text, script_text, related,
                   scene_id=scene_id, beat_ids=beat_ids, prev_text=from_v.body if from_v else None,
                   notes=[n.text for n in notes], pictures=pictures)
    lineage = {"from_version_id": str(from_v.id) if from_v else None,
               "notes": [{"id": str(n.id), "text": n.text} for n in notes],
               "breakdown_version_id": str(up.approved_version_id),
               "related": [t for t, _ in related]}
    return p, Plan(kind=kind, schema=brief.schema(kind, len(beat_ids) or None), beat_ids=beat_ids, beats=beats,
                   pictures=pictures, lineage=lineage)


def align_plans(plans: list[dict], beat_ids: list[str], beats: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """One shot plan per beat, in beat order. Plans are matched by beat id (by position when the ids
    do not match but the count does); a beat with no plan gets one drawn from the breakdown."""
    if not beat_ids:
        return plans, []
    audit: list[str] = []
    by_id = {str(p.get("beat_id")): p for p in plans}
    if not set(by_id) & set(beat_ids) and len(plans) == len(beat_ids):
        return [{**p, "beat_id": b} for p, b in zip(plans, beat_ids, strict=True)], audit
    out = []
    for b in beat_ids:
        p = by_id.get(b)
        if p is None:
            d = beats.get(b, {})
            p = {"beat_id": b, "action": d.get("shown", ""), "size": "", "angle": "", "lens_mm": 35, "move": "static",
                 "light": "", "keyframe_prompt": d.get("iconic_frame", ""), "motion_prompt": "",
                 "seconds": d.get("seconds") or 3, "transition_in": "cut", "transition_out": "cut",
                 "keyframe_origin": "new"}
            audit.append(f"Beat {b} had no shot plan; one was drawn from the breakdown.")
        out.append(p)
    extra = [k for k in by_id if k not in beat_ids]
    if extra:
        audit.append("Plans for beats not in this scene were left out: " + ", ".join(extra) + ".")
    return out, audit


def _starter(ctx: JobContext):
    return types.SimpleNamespace(user_id=ctx.job.created_by, via="system")


@handler(JOB, pool="llm", max_attempts=1)
def draft(ctx: JobContext) -> dict:
    """Draft (or revise) one card and write it as a new version with its prompts and pictures."""
    model = ctx.input["model"]
    with tenant_session(ctx.company_id) as db:
        project = db.get(Project, ctx.project_id)
        row = load_card(db, project, ctx.input["key"])
        from_v = db.get(WorkVersion, uuid.UUID(ctx.input["from_version_id"])) if ctx.input.get("from_version_id") else None
        p, plan = card_prompt(db, project, row, from_v)
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
        title = row.item.title
    ctx.progress(f"Writing the {title} card" if from_v is None else f"Revising the {title} card from v{from_v.n}")
    result = ctx.llm(JOB, p.system, p.task, model, schema=plan.schema, stream=plan.schema is None,
                     images=[pic.media_id for pic in plan.pictures])
    ctx.check()
    data: dict[str, Any] = {"model": result.model or model,
                            "pictures_used": [dataclasses.asdict(pic) for pic in plan.pictures]}
    if plan.schema is not None:
        card = dict(result.data or {})
        if plan.kind == "scene":
            card["beats"], audit = align_plans(list(card.get("beats", [])), plan.beat_ids, plan.beats)
            if audit:
                data["audit"] = audit
        body = brief.render(plan.kind, card, title)
        data["card"] = card
    else:
        card = None
        body = result.text.strip()
    data["prompts"] = brief.prompts_of(plan.kind, body, card)
    with tenant_session(ctx.company_id) as db:
        it = db.get(WorkItem, row.item.id)
        plan.lineage.update(snapshot_id=str(snap), briefs=p.briefs, job_id=str(ctx.id))
        note_ids = [uuid.UUID(n["id"]) for n in plan.lineage.get("notes", [])]
        v = docs.add_version(db, it, body, role="revision" if from_v else "draft", by_model=True, data=data,
                             lineage=plan.lineage, notes_done=note_ids)
        activity.record(db, _starter(ctx), ctx.project_id, "created", CARD_VERSION, v.id,
                        f"The model wrote the {it.title} card v{v.n}",
                        {"n": v.n, "job_id": str(ctx.id), "key": it.key, "pictures": len(plan.pictures)})
        return {"version_id": str(v.id), "n": v.n, "prompts": len(data["prompts"]),
                "pictures_used": len(plan.pictures)}


# ---------------------------------------------------------------- routes

@router.get("/projects/{project_id}/cards")
def list_cards(project_id: uuid.UUID, auth: View, db: DBDep) -> CardsOut:
    project = load_project(db, auth, project_id)
    out = cards_out(db, project)
    if shares.is_guest(auth.project_role):  # a guest sees only cards with a version shared with them
        out.cards = [c for c in out.cards if c.latest_version_id and shares.visible(
            db, auth, project.id, CARD_VERSION, [c.latest_version_id])]
    return out


@router.post("/projects/{project_id}/cards/setup")
@activity.logged
def setup_cards(project_id: uuid.UUID, auth: Edit, db: DBDep) -> CardsOut:
    """Create the cards of the approved breakdown that do not exist yet; existing ones are untouched."""
    project = load_project(db, auth, project_id)
    made = setup(db, auth, project)
    if made["created"]:
        activity.record(db, auth, project.id, "created", "project", project.id,
                        f"{auth.user.name} set up {len(made['created'])} pre-production card"
                        f"{'s' if len(made['created']) != 1 else ''}", made)
    return cards_out(db, project)


class CardVersionOut(BaseModel):
    id: uuid.UUID
    n: int
    role: str
    by_model: bool
    body: str
    data: dict | None
    based_on: dict
    created_at: Any
    approved: bool


class CardDetail(BaseModel):
    card: CardOut
    versions: list[CardVersionOut]


@router.get("/projects/{project_id}/cards/{key}")
def get_card(project_id: uuid.UUID, key: str, auth: View, db: DBDep) -> CardDetail:
    project = load_project(db, auth, project_id)
    load_card(db, project, key)
    card = next(c for c in cards_out(db, project).cards if c.key == key)
    vs = docs.versions(db, card.item_id)
    seen = shares.visible(db, auth, project.id, CARD_VERSION, [v.id for v in vs])
    vs = [v for v in vs if v.id in seen]
    if shares.is_guest(auth.project_role) and not vs:
        raise not_found("No such card.")
    return CardDetail(card=card, versions=[CardVersionOut(
        id=v.id, n=v.n, role=v.role, by_model=v.by_model, body=v.body, data=v.data, based_on=v.based_on or {},
        created_at=v.created_at, approved=v.id == card.approved_version_id) for v in vs])


class DraftIn(BaseModel):
    max_cost_usd: float | None = Field(default=None, ge=0)
    from_version_id: uuid.UUID | None = None


def _from_version(db: DB, row, version_id: uuid.UUID | None) -> WorkVersion | None:
    if version_id is None:
        return None
    v = db.get(WorkVersion, version_id)
    if v is None or v.item_id != row.item.id:
        raise not_found("Version not found.")
    return v


@router.get("/projects/{project_id}/cards/{key}/estimate")
def estimate_card(project_id: uuid.UUID, key: str, auth: Edit, db: DBDep,
                  from_version_id: uuid.UUID | None = None) -> dict:
    """What drafting this card (or revising `from_version_id`) is expected to cost, from the same
    prompt the draft would send: {cost_usd, included, model, input_chars}, as /writing/estimate."""
    from studio.llm.estimate import estimate as llm_estimate
    project = load_project(db, auth, project_id)
    row = load_card(db, project, key)
    p, _ = card_prompt(db, project, row, _from_version(db, row, from_version_id))
    return llm_estimate(JOB, quote.writing_model(), p.input_chars).as_dict()


@router.post("/projects/{project_id}/cards/{key}/drafts", status_code=status.HTTP_202_ACCEPTED,
             response_model=JobOut)
@activity.not_logged("queues a job; the job records the version it writes")
def draft_card(project_id: uuid.UUID, key: str, body: DraftIn, auth: Edit, db: DBDep) -> Job:
    """Queue a draft of one card (or, with from_version_id, a revision answering its open notes)."""
    project = load_project(db, auth, project_id)
    row = load_card(db, project, key)
    from_v = _from_version(db, row, body.from_version_id)
    p, _ = card_prompt(db, project, row, from_v)
    model = quote.writing_model()
    quote.check(JOB, model, p.input_chars, body.max_cost_usd)
    return queue.enqueue(db, project.company_id, JOB, {
        "item_id": str(row.item.id), "key": key, "from_version_id": str(from_v.id) if from_v else None,
        "model": model, "max_cost_usd": body.max_cost_usd}, project_id=project.id, created_by=auth.user.id)


class CardEditIn(BaseModel):
    body: str = Field(min_length=1, max_length=500_000)
    notes_done: list[uuid.UUID] = Field(default_factory=list)


@router.post("/projects/{project_id}/cards/{key}/versions", status_code=status.HTTP_201_CREATED)
@activity.logged
def hand_edit(project_id: uuid.UUID, key: str, body: CardEditIn, auth: Edit, db: DBDep) -> CardVersionOut:
    """A person's edit of a card, saved as a new version "by you" (never overwrites one)."""
    project = load_project(db, auth, project_id)
    row = load_card(db, project, key)
    data = {"prompts": brief.prompts_of(row.kind, body.body, None)}
    try:
        v = docs.add_version(db, row.item, body.body, role="hand", by_user_id=auth.user.id, data=data,
                             notes_done=body.notes_done)
    except docs.Invalid as e:
        raise service.invalid(str(e)) from None
    activity.record(db, auth, project.id, "created", CARD_VERSION, v.id,
                    f"{auth.user.name} edited the {row.item.title} card (v{v.n})", {"n": v.n, "key": key})
    return CardVersionOut(id=v.id, n=v.n, role=v.role, by_model=v.by_model, body=v.body, data=v.data,
                          based_on=v.based_on or {}, created_at=v.created_at,
                          approved=v.id == row.item.approved_version_id)
