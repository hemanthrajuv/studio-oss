# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shot reference routes.

GET    /shots/{id}/references          projects.view (seeds on first open); flags and the model limit warning
POST   /shots/{id}/references          content.edit; a role is required
POST   /shots/{id}/references/seed     content.edit; re-seed (seeded rows replaced, the director's kept)
PUT    /shots/{id}/references/order    content.edit; ids in the order they are sent
PATCH  /shot-references/{id}           content.edit; role, note, position
DELETE /shot-references/{id}           content.edit
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, not_found, require
from studio.generation import catalog, shot_refs
from studio.generation.models import ShotReference
from studio.projects import activity
from studio.projects.errors import ApiError

router = APIRouter(tags=["shot references"])

ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require("content.edit", project_param=None, project_from_item=True))]


class RefOut(BaseModel):
    id: uuid.UUID
    shot_id: uuid.UUID
    source_kind: str
    media_id: uuid.UUID
    role: str
    note: str
    position: int
    origin: str
    reference_id: uuid.UUID | None
    lock_id: uuid.UUID | None
    keyframe_id: uuid.UUID | None
    subject_asset_id: uuid.UUID | None
    duplicates: list[dict[str, Any]] = Field(description="Other references that teach the same thing.")
    flag: str | None = None
    sent: bool = True
    created_at: dt.datetime


class RefsOut(BaseModel):
    references: list[RefOut]
    model_id: str | None
    limit: dict[str, Any] | None
    roles: list[str]


class RefIn(BaseModel):
    media_id: uuid.UUID
    role: str | None = None
    note: str = ""
    source_kind: str = "upload"
    reference_id: uuid.UUID | None = None
    keyframe_id: uuid.UUID | None = None
    subject_asset_id: uuid.UUID | None = None


class RefPatch(BaseModel):
    role: str | None = None
    note: str | None = None
    position: int | None = None


class OrderIn(BaseModel):
    ids: list[uuid.UUID]


def _shot(db, auth: Auth, shot_id: uuid.UUID):
    from studio.preproduction.shots import load_shot
    return load_shot(db, auth, shot_id)


def _model_for(db, auth: Auth, shot, model_id: str | None) -> tuple[str | None, int | None, str]:
    if model_id is None:
        from studio.generation import model_settings
        res = model_settings.try_resolve(db, auth.company_id, shot.project_id, "keyframe_draft", shot.complexity_band)
        model_id = res.model_id if res else None
    if model_id is None:
        return None, None, "the model"
    cm = catalog.find(db, auth.company_id, model_id)
    if cm is None:
        return model_id, None, model_id
    return model_id, cm.spec.max_refs or None, cm.spec.label


def refs_out(db, auth: Auth, shot, model_id: str | None = None) -> RefsOut:
    refs = shot_refs.rows(db, shot.id)
    dupes = shot_refs.duplicates(refs)
    mid, max_refs, label = _model_for(db, auth, shot, model_id)
    limit = shot_refs.limit_warning(refs, max_refs, label)
    left = set(limit["left_out"]) if limit else set()
    out = []
    for r in refs:
        d = [{"with": x["with"], "reason": x["reason"]} for x in dupes.get(r.id, [])]
        out.append(RefOut(id=r.id, shot_id=r.shot_id, source_kind=r.source_kind, media_id=r.media_id, role=r.role,
                          note=r.note, position=r.position, origin=r.origin, reference_id=r.reference_id,
                          lock_id=r.lock_id, keyframe_id=r.keyframe_id, subject_asset_id=r.subject_asset_id,
                          duplicates=d,
                          flag=f"{shot_refs.SAME_THING}: keep one" if d else None, sent=r.id not in left,
                          created_at=r.created_at))
    return RefsOut(references=out, model_id=mid, limit=limit, roles=list(shot_refs.ROLES))


def _check_inputs(db, project_id: uuid.UUID, body: RefIn) -> None:
    """Every id taken from the body must belong to the shot's project (a library asset may also be
    company-wide); anything else is 404, as if it did not exist."""
    from studio.db.models import Asset
    from studio.generation.models import Keyframe
    from studio.preproduction.models import LibraryAsset
    from studio.references.models import Reference
    a = db.get(Asset, body.media_id)
    if a is None or a.project_id != project_id or not (a.content_type or "").startswith("image/"):
        raise not_found("No such picture.")
    if body.reference_id is not None:
        r = db.get(Reference, body.reference_id)
        if r is None or r.project_id != project_id:
            raise not_found("No such reference.")
    if body.keyframe_id is not None:
        k = db.get(Keyframe, body.keyframe_id)
        if k is None or k.project_id != project_id:
            raise not_found("No such keyframe.")
    if body.subject_asset_id is not None:
        la = db.get(LibraryAsset, body.subject_asset_id)
        if la is None or la.project_id not in (None, project_id):
            raise not_found("No such asset.")


def _record(db, auth: Auth, shot, verb: str, summary: str, data: dict | None = None) -> None:
    activity.record(db, auth, shot.project_id, verb, "shot", shot.id, summary, data or {})


@router.get("/shots/{shot_id}/references")
def list_refs(shot_id: uuid.UUID, auth: ItemView, db: DBDep, model_id: str | None = None) -> RefsOut:
    shot = _shot(db, auth, shot_id)
    from studio.generation.keyframe_routes import is_guest
    if is_guest(db, auth, shot.project_id):  # the references a frame is made from are the team's working material
        raise ApiError(403, "forbidden", "Shot references are the team's working material.", permission="content.edit")
    shot_refs.ensure_seeded(db, shot, created_by=auth.user_id)
    return refs_out(db, auth, shot, model_id)


@router.post("/shots/{shot_id}/references", status_code=201)
@activity.logged
def add_ref(shot_id: uuid.UUID, body: RefIn, auth: ItemEdit, db: DBDep) -> RefsOut:
    shot = _shot(db, auth, shot_id)
    _check_inputs(db, shot.project_id, body)
    try:
        r = shot_refs.add(db, shot, media_id=body.media_id, role=body.role, note=body.note,
                          source_kind=body.source_kind, reference_id=body.reference_id, keyframe_id=body.keyframe_id,
                          subject_asset_id=body.subject_asset_id, created_by=auth.user_id)
    except ValueError as e:
        raise ApiError(422, "role_required" if not body.role or body.role not in shot_refs.ROLES else "invalid",
                       str(e)) from None
    _record(db, auth, shot, "added", f"{auth.user.name} added a {r.role} reference to shot {shot.code}",
            {"shot_reference_id": str(r.id)})
    return refs_out(db, auth, shot)


@router.post("/shots/{shot_id}/references/seed")
@activity.logged
def reseed(shot_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> RefsOut:
    shot = _shot(db, auth, shot_id)
    shot_refs.seed(db, shot, created_by=auth.user_id)
    _record(db, auth, shot, "seeded", f"{auth.user.name} re-seeded the references of shot {shot.code}")
    return refs_out(db, auth, shot)


@router.put("/shots/{shot_id}/references/order")
@activity.logged
def reorder(shot_id: uuid.UUID, body: OrderIn, auth: ItemEdit, db: DBDep) -> RefsOut:
    shot = _shot(db, auth, shot_id)
    try:
        shot_refs.reorder(db, shot.id, body.ids)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from None
    _record(db, auth, shot, "reordered", f"{auth.user.name} reordered the references of shot {shot.code}")
    return refs_out(db, auth, shot)


def _ref(db, auth: Auth, ref_id: uuid.UUID):
    r = db.get(ShotReference, ref_id)
    if r is None:
        raise not_found("No such reference.")
    return r, _shot(db, auth, r.shot_id)


@router.patch("/shot-references/{ref_id}")
@activity.logged
def patch_ref(ref_id: uuid.UUID, body: RefPatch, auth: ItemEdit, db: DBDep) -> RefsOut:
    r, shot = _ref(db, auth, ref_id)
    if body.role is not None:
        if body.role not in shot_refs.ROLES:
            raise ApiError(422, "role_required", shot_refs.MISSING_ROLE)
        r.role = body.role
    if body.note is not None:
        r.note = body.note
    if body.position is not None:
        r.position = body.position
    r.origin = "you"  # a reference the director touched survives a re-seed
    db.flush()
    _record(db, auth, shot, "edited", f"{auth.user.name} changed a reference of shot {shot.code}",
            {"shot_reference_id": str(r.id)})
    return refs_out(db, auth, shot)


@router.delete("/shot-references/{ref_id}", status_code=204)
@activity.logged
def delete_ref(ref_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> Response:
    r, shot = _ref(db, auth, ref_id)
    db.delete(r)
    db.flush()
    _record(db, auth, shot, "removed", f"{auth.user.name} removed a {r.role} reference from shot {shot.code}",
            {"shot_reference_id": str(ref_id)})
    return Response(status_code=204)
