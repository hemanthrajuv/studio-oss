# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shot writes: shots from approved scene cards, create, edit, split, archive, the "needs a look" plan
diff when a scene card is re-approved, reordering (shots in a scene, scenes as blocks) and the board
frame. Every change writes a `shot_revisions` row in the same transaction; codes never change.

Reads (list in film order, one shot, its revisions) are in studio.preproduction.shots.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset as Media
from studio.db.models import Project
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.preproduction import actions, complexity
from studio.preproduction.cards import CARD
from studio.preproduction.models import BreakdownElement, Shot, ShotRevision
from studio.preproduction.order import film_order
from studio.preproduction.registrations import SHOT
from studio.preproduction.shots import ShotOut, load_shot, shot_out
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.writing import docs
from studio.writing.models import WorkItem, WorkVersion

router = APIRouter(tags=["shots"])

Edit = Annotated[Auth, Depends(require("content.edit"))]
ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require("content.edit", project_param=None, project_from_item=True))]

EDITABLE = ("size", "angle", "lens_mm", "move", "light", "seconds", "action", "keyframe_prompt", "motion_prompt",
            "keyframe_origin", "transition_in", "transition_out", "screen_direction", "has_text", "pair_type",
            "keep_length")
PLAN_FIELDS = ("action", "size", "angle", "lens_mm", "move", "light", "keyframe_prompt", "motion_prompt",
               "seconds", "transition_in", "transition_out", "keyframe_origin")
NUMERIC = ("lens_mm", "seconds")


def conflict(error: str, detail: str, **extra) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, error, detail, **extra)


# ---------------------------------------------------------------- values and revisions

def jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dt.datetime):
        return v.isoformat()
    return v


def values(shot: Shot, fields) -> dict:
    return {f: jsonable(getattr(shot, f)) for f in fields}


def same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float, Decimal)) and isinstance(b, (int, float, Decimal)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def set_fields(shot: Shot, changes: dict) -> dict:
    """Apply changes; returns {field: (before, after)} for the ones that differ."""
    diff = {}
    for f, v in changes.items():
        if f in NUMERIC and v is not None:
            v = Decimal(str(v))
        old = getattr(shot, f)
        if not same(jsonable(old), jsonable(v)):
            diff[f] = (jsonable(old), jsonable(v))
            setattr(shot, f, v)
    return diff


def revise(db: DB, shot: Shot, by: uuid.UUID | None, reason: str, diff: dict) -> ShotRevision:
    r = ShotRevision(company_id=shot.company_id, shot_id=shot.id, by=by, reason=reason,
                     before={k: b for k, (b, _) in diff.items()}, after={k: a for k, (_, a) in diff.items()})
    db.add(r)
    shot.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return r


# ---------------------------------------------------------------- complexity

def _element(db: DB, project_id: uuid.UUID, kind: str, key: str | None) -> BreakdownElement | None:
    if not key:
        return None
    return db.scalar(select(BreakdownElement).where(BreakdownElement.project_id == project_id,
                                                    BreakdownElement.kind == kind, BreakdownElement.key == key))


def facts_for(db: DB, shot: Shot) -> complexity.ShotFacts:
    """Complexity inputs from the shot and its beat: who is in frame (scene characters named in the
    action), which of them are tracked cast, and whether the beat has words said."""
    scene = db.get(BreakdownElement, shot.scene_element_id) if shot.scene_element_id else None
    beat = _element(db, shot.project_id, "beat", shot.beat_key)
    cast = db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == shot.project_id,
                                                     BreakdownElement.kind == "character",
                                                     BreakdownElement.removed.is_(False))).all()
    tracked = {str(c.data.get("name") or c.key).lower() for c in cast if c.data.get("tracked")}
    names = [str(n) for n in (scene.data.get("characters") if scene else None) or []]
    names += [str(c.data.get("name") or c.key) for c in cast if str(c.data.get("name") or c.key) not in names]
    text = f"{shot.action} {shot.keyframe_prompt}"
    present = complexity.people_named(text, names)
    people = len(present) or (1 if complexity.mentions_a_person(shot.action) else 0)
    said = str((beat.data.get("said") if beat else "") or "").strip()
    return complexity.ShotFacts(size=shot.size or "", move=shot.move or "", seconds=float(shot.seconds or 0),
                                action=shot.action or "", prompts=f"{shot.keyframe_prompt} {shot.motion_prompt}",
                                people=people, tracked_faces=sum(1 for n in present if n.lower() in tracked),
                                dialogue=bool(said))


def rescore(db: DB, shot: Shot) -> dict:
    """Recompute complexity; returns {field: (before, after)} for what changed."""
    c = complexity.score(facts_for(db, shot))
    return set_fields(shot, {"complexity": c.score, "complexity_band": c.band, "complexity_factors": c.factors})


# ---------------------------------------------------------------- scene cards → shots

def scene_cards(db: DB, project_id: uuid.UUID) -> list[WorkItem]:
    return list(db.scalars(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == CARD,
                                                  WorkItem.key.like("scene:%"))))


def plans_of(v: WorkVersion | None) -> list[dict]:
    card = (v.data or {}).get("card") if v is not None and isinstance(v.data, dict) else None
    return list((card or {}).get("beats") or [])


def plan_values(plan: dict) -> dict:
    out = {}
    for f in PLAN_FIELDS:
        if f in plan and plan[f] is not None:
            v = plan[f]
            if f in NUMERIC:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    continue
                if v <= 0:
                    continue
            elif f == "keyframe_origin" and v not in ("new", "previous_last_frame"):
                continue
            out[f] = v
    return out


def next_position(db: DB, project_id: uuid.UUID, scene_element_id: uuid.UUID | None) -> int:
    cur = db.scalar(select(func.max(Shot.position)).where(Shot.project_id == project_id,
                                                          Shot.scene_element_id == scene_element_id
                                                          if scene_element_id else Shot.scene_element_id.is_(None)))
    return 0 if cur is None else cur + 1


def free_code(db: DB, project_id: uuid.UUID, code: str) -> str:
    taken = set(db.scalars(select(Shot.code).where(Shot.project_id == project_id, Shot.code.like(f"{code}%"))))
    if code not in taken:
        return code
    k = 2
    while f"{code}.{k}" in taken:
        k += 1
    return f"{code}.{k}"


def new_shot(db: DB, project: Project, by: uuid.UUID | None, *, code: str, scene_element_id: uuid.UUID | None,
             beat_key: str | None, fields: dict, source_card_version: uuid.UUID | None = None,
             position: int | None = None) -> Shot:
    shot = Shot(company_id=project.company_id, project_id=project.id, scene_element_id=scene_element_id,
                beat_key=beat_key, code=code, created_by=by, source_card_version=source_card_version,
                position=next_position(db, project.id, scene_element_id) if position is None else position)
    for f, v in fields.items():
        setattr(shot, f, Decimal(str(v)) if f in NUMERIC and v is not None else v)
    try:
        with db.begin_nested():
            db.add(shot)
            db.flush()
    except IntegrityError:
        raise conflict("duplicate_code", f"There is already a shot {code} in this project.") from None
    db.refresh(shot)
    rescore(db, shot)
    revise(db, shot, by, "create", {k: (None, v) for k, v in values(shot, ("code",) + EDITABLE).items()})
    return shot


def from_cards(db: DB, project: Project, by: uuid.UUID | None) -> tuple[list[Shot], list[str]]:
    """One shot per beat shot plan of every approved scene card, skipping beats that have a shot."""
    created: list[Shot] = []
    waiting: list[str] = []
    have = set(db.scalars(select(Shot.beat_key).where(Shot.project_id == project.id, Shot.beat_key.is_not(None))))
    for it in sorted(scene_cards(db, project.id), key=lambda i: i.key):
        v = db.get(WorkVersion, it.approved_version_id) if it.approved_version_id else None
        plans = plans_of(v)
        if not plans:
            waiting.append(it.title)
            continue
        scene = _element(db, project.id, "scene", it.key.split(":", 1)[1])
        for plan in plans:
            beat = str(plan.get("beat_id") or "").strip()
            if not beat or beat in have:
                continue
            created.append(new_shot(db, project, by, code=free_code(db, project.id, beat),
                                    scene_element_id=scene.id if scene else None, beat_key=beat,
                                    fields=plan_values(plan), source_card_version=v.id))
            have.add(beat)
    return created, waiting


# ---------------------------------------------------------------- needs a look

def scene_card_for(db: DB, shot: Shot) -> WorkItem | None:
    scene = db.get(BreakdownElement, shot.scene_element_id) if shot.scene_element_id else None
    if scene is None:
        return None
    return db.scalar(select(WorkItem).where(WorkItem.project_id == shot.project_id, WorkItem.kind == CARD,
                                            WorkItem.key == f"scene:{scene.key}"))


def _scene_card_approved(db: DB, it: WorkItem, v: WorkVersion, by: uuid.UUID | None) -> None:
    """A newer scene card version was approved: its shots made from another version need a look."""
    if not it.key.startswith("scene:"):
        return
    scene = _element(db, it.project_id, "scene", it.key.split(":", 1)[1])
    if scene is None:
        return
    for shot in db.scalars(select(Shot).where(Shot.project_id == it.project_id, Shot.scene_element_id == scene.id,
                                              Shot.archived_at.is_(None), Shot.source_card_version.is_not(None),
                                              Shot.source_card_version != v.id, Shot.needs_look.is_(False))):
        shot.needs_look = True
    db.flush()


docs.on_approved(CARD, _scene_card_approved)


class FieldDiff(BaseModel):
    field: str
    current: Any
    proposed: Any


class PlanOut(BaseModel):
    needs_look: bool
    card_version_id: uuid.UUID | None
    card_n: int | None
    from_version_id: uuid.UUID | None
    from_n: int | None
    has_plan: bool = Field(description="The approved card has a plan for this shot's beat.")
    fields: list[FieldDiff]


def plan_diff(db: DB, shot: Shot) -> tuple[WorkVersion | None, dict, list[FieldDiff]]:
    it = scene_card_for(db, shot)
    v = db.get(WorkVersion, it.approved_version_id) if it is not None and it.approved_version_id else None
    plan = next((p for p in plans_of(v) if str(p.get("beat_id")) == shot.beat_key), None)
    proposed = plan_values(plan) if plan else {}
    cur = values(shot, PLAN_FIELDS)
    diffs = [FieldDiff(field=f, current=cur[f], proposed=jsonable(p)) for f, p in proposed.items()
             if not same(cur[f], p)]
    return v, proposed, diffs


def plan_out(db: DB, shot: Shot) -> PlanOut:
    v, proposed, diffs = plan_diff(db, shot)
    src = db.get(WorkVersion, shot.source_card_version) if shot.source_card_version else None
    return PlanOut(needs_look=shot.needs_look, card_version_id=v.id if v else None, card_n=v.n if v else None,
                   from_version_id=src.id if src else None, from_n=src.n if src else None,
                   has_plan=bool(proposed), fields=diffs if shot.needs_look else [])


# ---------------------------------------------------------------- reads added here

class ShotChanged(BaseModel):
    shot: ShotOut
    revision_id: uuid.UUID | None


def _record(db: DB, auth: Auth, shot: Shot, verb: str, summary: str, data: dict | None = None) -> None:
    activity.record(db, auth, shot.project_id, verb, SHOT, shot.id, summary, data or {})


# ---------------------------------------------------------------- routes: create

class FromCardsOut(BaseModel):
    created: list[ShotOut]
    waiting: list[str] = Field(description="Scene cards with no approved version holding a shot plan.")


@router.post("/projects/{project_id}/shots/from-cards")
@activity.logged
def create_from_cards(project_id: uuid.UUID, auth: Edit, db: DBDep) -> FromCardsOut:
    """Create a shot for every beat plan of the approved scene cards; beats that have one are skipped."""
    project = load_project(db, auth, project_id)
    created, waiting = from_cards(db, project, auth.user.id)
    if created:
        activity.record(db, auth, project.id, "created", SHOT, created[0].id,
                        f"{auth.user.name} created {len(created)} shot{'s' if len(created) != 1 else ''} from "
                        "the scene cards", {"codes": [s.code for s in created]})
    return FromCardsOut(created=[shot_out(s) for s in created], waiting=waiting)


class ShotFields(BaseModel):
    size: str | None = Field(default=None, max_length=200)
    angle: str | None = Field(default=None, max_length=200)
    lens_mm: float | None = Field(default=None, gt=0, le=2000)
    move: str | None = Field(default=None, max_length=500)
    light: str | None = Field(default=None, max_length=2000)
    seconds: float | None = Field(default=None, gt=0, le=3600)
    action: str | None = Field(default=None, max_length=2000)
    keyframe_prompt: str | None = Field(default=None, max_length=20_000)
    motion_prompt: str | None = Field(default=None, max_length=20_000)
    keyframe_origin: Literal["new", "previous_last_frame"] | None = None
    transition_in: str | None = Field(default=None, max_length=200)
    transition_out: str | None = Field(default=None, max_length=200)
    screen_direction: Literal["ltr", "rtl", "neutral"] | None = None
    has_text: bool | None = None
    pair_type: Literal["cut_inside", "take_whole"] | None = None
    keep_length: bool | None = None


NOT_NULL = {"seconds", "action", "keyframe_prompt", "motion_prompt", "keyframe_origin", "screen_direction",
            "has_text", "pair_type", "keep_length"}


def _given(body: ShotFields) -> dict:
    out = {}
    for f in body.model_fields_set & set(EDITABLE):
        v = getattr(body, f)
        if v is None and f in NOT_NULL:
            raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", f"{f} cannot be empty.")
        out[f] = v
    return out


class ShotIn(ShotFields):
    code: str = Field(min_length=1, max_length=40)
    scene_element_id: uuid.UUID | None = None
    beat_key: str | None = Field(default=None, max_length=200)


@router.post("/projects/{project_id}/shots", status_code=status.HTTP_201_CREATED)
@activity.logged
def create_shot(project_id: uuid.UUID, body: ShotIn, auth: Edit, db: DBDep) -> ShotOut:
    project = load_project(db, auth, project_id)
    if body.scene_element_id is not None:
        scene = db.get(BreakdownElement, body.scene_element_id)
        if scene is None or scene.project_id != project.id or scene.kind != "scene":
            raise not_found("No such scene.")
    shot = new_shot(db, project, auth.user.id, code=body.code.strip(), scene_element_id=body.scene_element_id,
                    beat_key=body.beat_key, fields=_given(body))
    _record(db, auth, shot, "created", f"{auth.user.name} added shot {shot.code}")
    return shot_out(shot)


# ---------------------------------------------------------------- routes: edit, split, archive

@router.patch("/shots/{shot_id}", openapi_extra={"x-agent-tool": {"name": "update_shot", "kind": "write", "summary": "Change shot {shot_id}"}})
def edit_shot(shot_id: uuid.UUID, body: ShotFields, auth: ItemEdit, db: DBDep) -> ShotChanged:
    """Change a shot's plan; complexity is recomputed and the change kept as one revision."""
    shot = load_shot(db, auth, shot_id)
    if shot.archived_at is not None:
        raise conflict("archived", "This shot is archived.")
    diff = set_fields(shot, _given(body))
    if not diff:
        return ShotChanged(shot=shot_out(shot), revision_id=None)
    diff.update(rescore(db, shot))
    r = revise(db, shot, auth.user.id, "edit", diff)
    _record(db, auth, shot, "edited", f"{auth.user.name} edited shot {shot.code}",
            {"fields": sorted(k for k in diff if not k.startswith("complexity"))})
    return ShotChanged(shot=shot_out(shot), revision_id=r.id)


def _make_room(db: DB, auth: Auth, shot: Shot, n: int) -> None:
    """Move the shots after `shot` in its scene down by n places (a reorder revision each)."""
    later = db.scalars(select(Shot).where(Shot.project_id == shot.project_id,
                                          Shot.scene_element_id == shot.scene_element_id
                                          if shot.scene_element_id else Shot.scene_element_id.is_(None),
                                          Shot.archived_at.is_(None), Shot.id != shot.id,
                                          Shot.position > shot.position)
                       .order_by(Shot.position).with_for_update()).all()
    for s in later:
        revise(db, s, auth.user.id, "reorder", set_fields(s, {"position": s.position + n}))


class SplitIn(BaseModel):
    actions: list[str] | None = Field(default=None, min_length=2, max_length=10,
                                      description="The actions to split into; default: as the one-action check reads them.")


class SplitOut(BaseModel):
    shots: list[ShotOut]


@router.post("/shots/{shot_id}/split")
def split_shot(shot_id: uuid.UUID, auth: ItemEdit, db: DBDep, body: SplitIn | None = None) -> SplitOut:
    """Split a shot holding several actions into one shot per action; its seconds are divided. The
    shot keeps its code and the first action; the new shots follow it (12B.2, 12B.3, ...)."""
    shot = load_shot(db, auth, shot_id)
    if shot.archived_at is not None:
        raise conflict("archived", "This shot is archived.")
    acts = [a.strip() for a in (body.actions if body and body.actions else actions.actions(shot.action)) if a.strip()]
    if len(acts) < 2:
        raise conflict("one_action", "This shot holds one action; there is nothing to split.")
    try:
        parts = actions.divide_seconds(float(shot.seconds), len(acts))
    except ValueError as e:
        raise conflict("too_short", str(e)) from None
    _make_room(db, auth, shot, len(acts) - 1)
    project = db.get(Project, shot.project_id)
    base = values(shot, EDITABLE)
    diff = set_fields(shot, {"action": acts[0], "seconds": parts[0]})
    diff.update(rescore(db, shot))
    revise(db, shot, auth.user.id, "split", diff)
    out = [shot]
    for i, (act, secs) in enumerate(zip(acts[1:], parts[1:], strict=True), 1):
        fields = {**base, "action": act, "seconds": secs}
        s = Shot(company_id=shot.company_id, project_id=shot.project_id, scene_element_id=shot.scene_element_id,
                 beat_key=shot.beat_key, code=free_code(db, project.id, f"{shot.code}.{i + 1}"),
                 position=shot.position + i, source_card_version=shot.source_card_version, created_by=auth.user.id)
        for f, v in fields.items():
            setattr(s, f, Decimal(str(v)) if f in NUMERIC and v is not None else v)
        db.add(s)
        db.flush()
        rescore(db, s)
        revise(db, s, auth.user.id, "split", {k: (None, v) for k, v in values(s, ("code",) + EDITABLE).items()}
               | {"split_from": (None, shot.code)})
        out.append(s)
    _record(db, auth, shot, "split", f"{auth.user.name} split shot {shot.code} into {len(out)} shots",
            {"codes": [s.code for s in out]})
    return SplitOut(shots=[shot_out(s) for s in out])


@router.post("/shots/{shot_id}/archive")
def archive_shot(shot_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> ShotOut:
    """Remove a shot from the film. Nothing is deleted: it is archived with its history."""
    shot = load_shot(db, auth, shot_id)
    if shot.archived_at is None:
        now = dt.datetime.now(dt.UTC)
        revise(db, shot, auth.user.id, "archive", {"archived_at": (None, now.isoformat())})
        shot.archived_at = now
        db.flush()
        _record(db, auth, shot, "archived", f"{auth.user.name} archived shot {shot.code}")
    return shot_out(shot)


# ---------------------------------------------------------------- routes: needs a look

@router.get("/shots/{shot_id}/plan")
def get_plan(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> PlanOut:
    """The approved scene card's plan for this shot, field by field against the shot (when it needs a
    look). The shot itself is not changed."""
    return plan_out(db, load_shot(db, auth, shot_id))


class PlanAcceptIn(BaseModel):
    fields: list[str] | None = Field(default=None, description="Fields to take from the new plan; default all.")


@router.post("/shots/{shot_id}/plan/accept")
def accept_plan(shot_id: uuid.UUID, auth: ItemEdit, db: DBDep, body: PlanAcceptIn | None = None) -> ShotChanged:
    shot = load_shot(db, auth, shot_id)
    if not shot.needs_look:
        raise conflict("no_look", "This shot does not need a look.")
    v, proposed, diffs = plan_diff(db, shot)
    if v is None:
        raise conflict("no_plan", "The scene card has no approved version.")
    chosen = set(body.fields) if body and body.fields is not None else {d.field for d in diffs}
    unknown = chosen - set(PLAN_FIELDS)
    if unknown:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", f"Unknown fields: {', '.join(sorted(unknown))}")
    diff = set_fields(shot, {f: proposed[f] for f in chosen if f in proposed})
    diff.update(rescore(db, shot))
    diff.update(set_fields(shot, {"source_card_version": v.id, "needs_look": False}))
    r = revise(db, shot, auth.user.id, "accept_plan", diff)
    _record(db, auth, shot, "edited", f"{auth.user.name} took the new plan for shot {shot.code}",
            {"fields": sorted(chosen & set(proposed)), "card_version_id": str(v.id)})
    return ShotChanged(shot=shot_out(shot), revision_id=r.id)


@router.post("/shots/{shot_id}/plan/dismiss")
def dismiss_plan(shot_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> ShotChanged:
    shot = load_shot(db, auth, shot_id)
    if not shot.needs_look:
        raise conflict("no_look", "This shot does not need a look.")
    v, _, _ = plan_diff(db, shot)
    diff = set_fields(shot, {"needs_look": False, **({"source_card_version": v.id} if v else {})})
    r = revise(db, shot, auth.user.id, "dismiss_plan", diff)
    _record(db, auth, shot, "edited", f"{auth.user.name} kept shot {shot.code} as it is", {})
    return ShotChanged(shot=shot_out(shot), revision_id=r.id)


# ---------------------------------------------------------------- routes: order and board frame

class ShotOrderIn(BaseModel):
    scene_element_id: uuid.UUID | None = None
    shot_ids: list[uuid.UUID] = Field(min_length=1, max_length=2000)


class OrderOut(BaseModel):
    moved: list[str]
    shots: list[ShotOut]


def _stale() -> ApiError:
    return conflict("stale_order", "The shot list changed since it was loaded; reload and try again.")


@router.post("/projects/{project_id}/shots/order")
@activity.logged
def order_shots(project_id: uuid.UUID, body: ShotOrderIn, auth: Edit, db: DBDep) -> OrderOut:
    """Reorder the shots of one scene: the full ordered list of its active shot ids."""
    project = load_project(db, auth, project_id)
    current = db.scalars(select(Shot).where(Shot.project_id == project.id, Shot.archived_at.is_(None),
                                            Shot.scene_element_id == body.scene_element_id
                                            if body.scene_element_id else Shot.scene_element_id.is_(None))
                         .with_for_update()).all()
    by_id = {s.id: s for s in current}
    if len(set(body.shot_ids)) != len(body.shot_ids) or set(body.shot_ids) != set(by_id):
        raise _stale()
    moved = []
    for i, sid in enumerate(body.shot_ids):
        s = by_id[sid]
        diff = set_fields(s, {"position": i})
        if diff:
            revise(db, s, auth.user.id, "reorder", diff)
            moved.append(s.code)
    if moved:
        activity.record(db, auth, project.id, "reordered", SHOT, by_id[body.shot_ids[0]].id,
                        f"{auth.user.name} reordered shots " + ", ".join(by_id[i].code for i in body.shot_ids),
                        {"order": [by_id[i].code for i in body.shot_ids]})
    return OrderOut(moved=moved, shots=[shot_out(s) for s in film_order(db, project.id)])


class SceneOrderIn(BaseModel):
    scene_ids: list[uuid.UUID] = Field(min_length=1, max_length=2000)


@router.post("/projects/{project_id}/scenes/order")
@activity.logged
def order_scenes(project_id: uuid.UUID, body: SceneOrderIn, auth: Edit, db: DBDep) -> OrderOut:
    """Reorder scenes as blocks (the full ordered list of the breakdown's scene ids); each shot of a
    moved scene gains a reorder revision."""
    project = load_project(db, auth, project_id)
    scenes = db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == project.id,
                                                       BreakdownElement.kind == "scene",
                                                       BreakdownElement.removed.is_(False))
                        .order_by(BreakdownElement.position).with_for_update()).all()
    by_id = {s.id: s for s in scenes}
    if len(set(body.scene_ids)) != len(body.scene_ids) or set(body.scene_ids) != set(by_id):
        raise _stale()
    slots = sorted(s.position for s in scenes)  # keep the scenes' place among other elements
    if len(set(slots)) != len(slots):
        slots = list(range(len(scenes)))
    moved = []
    for slot, sid in zip(slots, body.scene_ids, strict=True):
        sc = by_id[sid]
        if sc.position == slot:
            continue
        old = sc.position
        sc.position = slot
        for s in db.scalars(select(Shot).where(Shot.scene_element_id == sc.id, Shot.archived_at.is_(None))):
            revise(db, s, auth.user.id, "reorder", {"scene_position": (old, slot)})
            moved.append(s.code)
    db.flush()
    if moved:
        activity.record(db, auth, project.id, "reordered", SHOT, by_id[body.scene_ids[0]].id,
                        f"{auth.user.name} reordered the scenes",
                        {"order": [str(by_id[i].data.get("id") or by_id[i].key) for i in body.scene_ids]})
    return OrderOut(moved=moved, shots=[shot_out(s) for s in film_order(db, project.id)])


class BoardFrameIn(BaseModel):
    media_id: uuid.UUID | None = Field(description="An uploaded picture of this project; null clears the slot.")


@router.post("/shots/{shot_id}/board-frame")
def board_frame(shot_id: uuid.UUID, body: BoardFrameIn, auth: ItemEdit, db: DBDep) -> ShotChanged:
    """Put an uploaded sketch in the shot's keyframe slot (kept in the shot's history)."""
    shot = load_shot(db, auth, shot_id)
    if body.media_id is not None:
        m = db.get(Media, body.media_id)
        if m is None or m.project_id != shot.project_id or not m.content_type.startswith("image/"):
            raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", "That file is not a picture in this project.")
    diff = set_fields(shot, {"board_frame_media_id": body.media_id})
    if not diff:
        return ShotChanged(shot=shot_out(shot), revision_id=None)
    r = revise(db, shot, auth.user.id, "board_frame", diff)
    _record(db, auth, shot, "edited", f"{auth.user.name} " + ("put a board frame on" if body.media_id else
                                                               "cleared the board frame of") + f" shot {shot.code}")
    return ShotChanged(shot=shot_out(shot), revision_id=r.id)
