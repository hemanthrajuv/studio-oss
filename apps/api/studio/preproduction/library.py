# SPDX-License-Identifier: AGPL-3.0-or-later
"""The asset library: characters, locations and props, company-wide or in one project, each state its
own asset; and character locks (descriptor + plate, versioned, held only after a passed test set).

Visibility: a company-wide asset is seen by every member of the company (not by guests); a project
asset only through access to its project, and a guest sees only those shared with them. Making an
asset company-wide (creating one, or promoting a project asset) needs `library.manage`.
"""
from __future__ import annotations

import datetime as dt
import functools
import pathlib
import re
import uuid
from typing import Annotated, Literal

import yaml
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset as Media
from studio.db.models import Project
from studio.deps import Auth, DBDep, Forbidden, load_project, not_found, project_access, require
from studio.people import shares
from studio.people.permissions import allows
from studio.preproduction.models import CharacterLock, LibraryAsset, LockTest, ProjectAsset
from studio.preproduction.registrations import LIBRARY_ASSET, LIBRARY_MANAGE
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.writing.models import WorkItem, WorkVersion

router = APIRouter(tags=["library"])

KINDS = ("character", "location", "prop")
LOCK_TESTS_FILE = pathlib.Path(__file__).resolve().parent / "lock_tests.yaml"

Edit = Annotated[Auth, Depends(require("content.edit"))]
ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require("content.edit", project_param=None, project_from_item=True))]
ItemApprove = Annotated[Auth, Depends(require("content.approve", project_param=None, project_from_item=True))]
Manage = Annotated[Auth, Depends(require(LIBRARY_MANAGE, project_param=None, project_from_item=True))]


def conflict(error: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, error, detail)


def invalid(detail: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", detail)


def display_name(a: LibraryAsset) -> str:
    return a.name + (f" ({a.state})" if a.state else "")


# ---------------------------------------------------------------- access

def authorize(db: DB, auth: Auth, asset: LibraryAsset, project: Project | None = None) -> None:
    """Allow the request on this asset or raise 404 (not visible) / 403 (no permission).

    A project asset is decided by its project (role there, shares for guests). A company-wide asset is
    decided by the workspace role, or, when the request names a project that uses it, by the role on
    that project."""
    if asset.project_id is not None:
        load_project(db, auth, asset.project_id)
        if not shares.can_see(db, auth, asset.project_id, LIBRARY_ASSET, asset.id):
            raise not_found("No such asset.")
        return
    if project is not None and uses(db, project.id, asset.id):
        if not shares.can_see(db, auth, project.id, LIBRARY_ASSET, asset.id):
            raise not_found("No such asset.")
        return
    if shares.is_guest(auth.role):
        raise not_found("No such asset.")
    if auth.permission is not None and not allows(auth.role, auth.permission):
        raise Forbidden(auth.permission)


def load_asset(db: DB, auth: Auth, asset_id: uuid.UUID, project: Project | None = None) -> LibraryAsset:
    asset = db.get(LibraryAsset, asset_id)
    if asset is None:
        raise not_found("No such asset.")
    authorize(db, auth, asset, project)
    return asset


def uses(db: DB, project_id: uuid.UUID, asset_id: uuid.UUID) -> bool:
    return db.get(ProjectAsset, (project_id, asset_id)) is not None


def use_in_project(db: DB, project: Project, asset: LibraryAsset, by: uuid.UUID | None) -> bool:
    """Record that a project uses an asset (its own or a company-wide one). True when newly added."""
    if asset.project_id not in (None, project.id):
        raise conflict("other_project", "That asset belongs to another project.")
    if uses(db, project.id, asset.id):
        return False
    db.add(ProjectAsset(project_id=project.id, asset_id=asset.id, company_id=project.company_id, added_by=by))
    db.flush()
    return True


def find_named(db: DB, project_id: uuid.UUID, kind: str, name: str, state: str | None = None) -> LibraryAsset | None:
    """A project asset of this kind and name (case and spaces ignored), its own first, then a
    company-wide one the project uses."""
    cond = [LibraryAsset.kind == kind, func.lower(func.btrim(LibraryAsset.name)) == name.strip().lower(),
            LibraryAsset.archived_at.is_(None)]
    cond.append(LibraryAsset.state.is_(None) if state is None
                else func.lower(func.btrim(LibraryAsset.state)) == state.strip().lower())
    used = select(ProjectAsset.asset_id).where(ProjectAsset.project_id == project_id)
    rows = db.scalars(select(LibraryAsset).where(*cond, or_(LibraryAsset.project_id == project_id,
                                                            LibraryAsset.id.in_(used)))).all()
    return next((a for a in rows if a.project_id == project_id), rows[0] if rows else None)


def create_asset(db: DB, company_id: uuid.UUID, kind: str, name: str, *, project_id: uuid.UUID | None,
                 by: uuid.UUID | None, tags: list[str] | None = None, state: str | None = None,
                 base: LibraryAsset | None = None) -> LibraryAsset:
    if kind not in KINDS:
        raise invalid(f"kind must be one of {', '.join(KINDS)}")
    if not name or not name.strip():
        raise invalid("An asset needs a name.")
    a = LibraryAsset(company_id=company_id, project_id=project_id, kind=kind, name=name.strip(),
                     state=state.strip() if state else None, base_asset_id=base.id if base else None,
                     tags=clean_tags(tags or []), created_by=by)
    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError:
        raise conflict("duplicate", f"There is already a {kind} called {display_name(a)} here.") from None
    db.refresh(a)
    return a


def clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for t in tags:
        t = re.sub(r"\s+", " ", (t or "").strip().lower())
        if t and t not in out:
            out.append(t[:50])
    return out


# ---------------------------------------------------------------- read shapes

class LibraryAssetOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    state: str | None
    display_name: str
    base_asset_id: uuid.UUID | None
    project_id: uuid.UUID | None
    scope: Literal["company", "project"]
    tags: list[str]
    card_item_id: uuid.UUID | None
    cover_media_id: uuid.UUID | None
    created_at: dt.datetime
    archived_at: dt.datetime | None


class CardSummary(BaseModel):
    item_id: uuid.UUID
    project_id: uuid.UUID
    approved_version_id: uuid.UUID | None
    approved_n: int | None


class PictureOut(BaseModel):
    reference_id: uuid.UUID
    media_id: uuid.UUID | None
    title: str
    note: str


class ProjectRef(BaseModel):
    id: uuid.UUID
    title: str


class LockSummary(BaseModel):
    id: uuid.UUID
    n: int
    state: str


class LibraryAssetDetail(LibraryAssetOut):
    base: LibraryAssetOut | None
    states: list[LibraryAssetOut]
    used_by: list[ProjectRef]
    card: CardSummary | None
    pictures: list[PictureOut]
    lock: LockSummary | None


def asset_out(a: LibraryAsset) -> LibraryAssetOut:
    return LibraryAssetOut(id=a.id, kind=a.kind, name=a.name, state=a.state, display_name=display_name(a),
                    base_asset_id=a.base_asset_id, project_id=a.project_id,
                    scope="company" if a.project_id is None else "project", tags=list(a.tags or []),
                    card_item_id=a.card_item_id, cover_media_id=a.cover_media_id, created_at=a.created_at,
                    archived_at=a.archived_at)


def kept_pictures(db: DB, asset_id: uuid.UUID) -> list[PictureOut]:
    from studio.references.models import Reference, ReferenceLink
    rows = db.scalars(select(Reference).join(ReferenceLink, ReferenceLink.reference_id == Reference.id).where(
        ReferenceLink.target_kind == "asset", ReferenceLink.target_id == asset_id, Reference.status == "kept")
        .order_by(Reference.created_at)).all()
    return [PictureOut(reference_id=r.id, media_id=r.media_id, title=r.title, note=r.note) for r in rows]


def card_of(db: DB, a: LibraryAsset) -> tuple[WorkItem | None, WorkVersion | None]:
    it = db.get(WorkItem, a.card_item_id) if a.card_item_id else None
    v = db.get(WorkVersion, it.approved_version_id) if it is not None and it.approved_version_id else None
    return it, v


def held_lock(db: DB, asset_id: uuid.UUID) -> CharacterLock | None:
    return db.scalar(select(CharacterLock).where(CharacterLock.asset_id == asset_id, CharacterLock.state == "held"))


def asset_detail(db: DB, a: LibraryAsset) -> LibraryAssetDetail:
    base = db.get(LibraryAsset, a.base_asset_id) if a.base_asset_id else None
    states = db.scalars(select(LibraryAsset).where(LibraryAsset.base_asset_id == a.id,
                                                   LibraryAsset.archived_at.is_(None))
                        .order_by(LibraryAsset.state)).all()
    used = db.execute(select(Project.id, Project.title).join(ProjectAsset, ProjectAsset.project_id == Project.id)
                      .where(ProjectAsset.asset_id == a.id).order_by(Project.title)).all()
    it, v = card_of(db, a)
    lock = held_lock(db, a.id) or db.scalar(select(CharacterLock).where(CharacterLock.asset_id == a.id)
                                            .order_by(CharacterLock.n.desc()).limit(1))
    return LibraryAssetDetail(
        **asset_out(a).model_dump(), base=asset_out(base) if base else None, states=[asset_out(s) for s in states],
        used_by=[ProjectRef(id=i, title=t) for i, t in used],
        card=CardSummary(item_id=it.id, project_id=it.project_id, approved_version_id=v.id if v else None,
                         approved_n=v.n if v else None) if it else None,
        pictures=kept_pictures(db, a.id), lock=LockSummary(id=lock.id, n=lock.n, state=lock.state) if lock else None)


# ---------------------------------------------------------------- asset routes

@router.get("/library/assets")
def list_assets(auth: ItemView, db: DBDep, kind: Literal["character", "location", "prop"] | None = None,
                tag: str | None = None, scope: Literal["company", "project"] | None = None,
                q: str | None = Query(default=None, max_length=200), project_id: uuid.UUID | None = None,
                include_archived: bool = False) -> list[LibraryAssetOut]:
    """The assets a person can see: company-wide ones, and with `project_id` that project's own and the
    company-wide ones it uses. Project assets of other projects are never listed."""
    cond = []
    if project_id is not None:
        project = load_project(db, auth, project_id)
        used = select(ProjectAsset.asset_id).where(ProjectAsset.project_id == project.id)
        guest = shares.is_guest(auth.project_role)
        scopes = {"company": [LibraryAsset.project_id.is_(None)],
                  "project": [LibraryAsset.project_id == project.id]}.get(scope)
        if scopes is None:
            scopes = [or_(LibraryAsset.project_id.is_(None), LibraryAsset.project_id == project.id,
                          LibraryAsset.id.in_(used))]
        if guest:  # a guest sees only what the project uses and shared with them (filtered below)
            scopes.append(or_(LibraryAsset.project_id == project.id, LibraryAsset.id.in_(used)))
        cond += scopes
    else:
        project = None
        if shares.is_guest(auth.role) or scope == "project":
            return []
        cond.append(LibraryAsset.project_id.is_(None))
    if kind:
        cond.append(LibraryAsset.kind == kind)
    if tag:
        cond.append(LibraryAsset.tags.any(tag.strip().lower()))
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        cond.append(or_(func.lower(LibraryAsset.name).like(like), func.lower(func.coalesce(LibraryAsset.state, "")).like(like)))
    if not include_archived:
        cond.append(LibraryAsset.archived_at.is_(None))
    rows = db.scalars(select(LibraryAsset).where(*cond).order_by(
        LibraryAsset.kind, func.lower(LibraryAsset.name), LibraryAsset.state.nulls_first())).all()
    if project is not None:
        seen = shares.visible(db, auth, project.id, LIBRARY_ASSET, [a.id for a in rows])
        rows = [a for a in rows if a.id in seen]
    return [asset_out(a) for a in rows]


@router.get("/library/assets/{asset_id}")
def get_asset(asset_id: uuid.UUID, auth: ItemView, db: DBDep, project_id: uuid.UUID | None = None) -> LibraryAssetDetail:
    project = load_project(db, auth, project_id) if project_id else None
    return asset_detail(db, load_asset(db, auth, asset_id, project))


class LibraryAssetIn(BaseModel):
    kind: Literal["character", "location", "prop"]
    name: str = Field(min_length=1, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=30)
    project_id: uuid.UUID | None = Field(default=None, description="The project it belongs to; none = company-wide "
                                                                  "(needs library.manage).")


@router.post("/library/assets", status_code=status.HTTP_201_CREATED)
def create(body: LibraryAssetIn, auth: ItemEdit, db: DBDep) -> LibraryAssetOut:
    if body.project_id is not None:
        project = load_project(db, auth, body.project_id)
        a = create_asset(db, project.company_id, body.kind, body.name, project_id=project.id, by=auth.user.id,
                         tags=body.tags)
        use_in_project(db, project, a, auth.user.id)
        activity.record(db, auth, project.id, "created", LIBRARY_ASSET, a.id,
                        f"{auth.user.name} added the {a.kind} {display_name(a)}", {"kind": a.kind})
        return asset_out(a)
    if not allows(auth.role, LIBRARY_MANAGE):
        raise Forbidden(LIBRARY_MANAGE)
    a = create_asset(db, auth.company_id, body.kind, body.name, project_id=None, by=auth.user.id, tags=body.tags)
    return asset_out(a)


class LibraryAssetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=30)
    cover_media_id: uuid.UUID | None = None
    archived: bool | None = None


def _record_on_projects(db: DB, auth: Auth, a: LibraryAsset, verb: str, summary: str, data: dict) -> None:
    """Asset changes are logged on every project that uses the asset."""
    pids = db.scalars(select(ProjectAsset.project_id).where(ProjectAsset.asset_id == a.id)).all()
    for pid in set(pids) | ({a.project_id} if a.project_id else set()):
        activity.record(db, auth, pid, verb, LIBRARY_ASSET, a.id, summary, data)


@router.patch("/library/assets/{asset_id}")
def edit(asset_id: uuid.UUID, body: LibraryAssetPatch, auth: ItemEdit, db: DBDep) -> LibraryAssetOut:
    a = load_asset(db, auth, asset_id)
    changed: dict = {}
    fields = body.model_fields_set
    if "name" in fields and body.name and body.name.strip() != a.name:
        changed["name"] = [a.name, body.name.strip()]
        a.name = body.name.strip()
    if "tags" in fields and body.tags is not None:
        tags = clean_tags(body.tags)
        if tags != list(a.tags or []):
            changed["tags"] = [list(a.tags or []), tags]
            a.tags = tags
    if "cover_media_id" in fields:
        if body.cover_media_id is not None:
            asset_media(db, auth, a, body.cover_media_id)
        changed["cover_media_id"] = [str(a.cover_media_id) if a.cover_media_id else None,
                                     str(body.cover_media_id) if body.cover_media_id else None]
        a.cover_media_id = body.cover_media_id
    if "archived" in fields and body.archived is not None and body.archived != (a.archived_at is not None):
        changed["archived"] = [a.archived_at is not None, body.archived]
        a.archived_at = dt.datetime.now(dt.UTC) if body.archived else None
    if changed:
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            raise conflict("duplicate", f"There is already a {a.kind} called that here.") from None
        _record_on_projects(db, auth, a, "edited", f"{auth.user.name} edited the {a.kind} {display_name(a)}",
                            {"changed": changed})
    return asset_out(a)


class StateIn(BaseModel):
    state: str = Field(min_length=1, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=30)


@router.post("/library/assets/{asset_id}/states", status_code=status.HTTP_201_CREATED)
def add_state(asset_id: uuid.UUID, body: StateIn, auth: ItemEdit, db: DBDep) -> LibraryAssetOut:
    """Add a state (wet, night) as its own asset linked to its base, in the base's scope. It has no card,
    pictures or lock until some are made for it."""
    base = load_asset(db, auth, asset_id)
    if base.base_asset_id is not None:
        base = db.get(LibraryAsset, base.base_asset_id)
    a = create_asset(db, base.company_id, base.kind, base.name, project_id=base.project_id, by=auth.user.id,
                     tags=body.tags if body.tags is not None else list(base.tags or []), state=body.state, base=base)
    for pid in db.scalars(select(ProjectAsset.project_id).where(ProjectAsset.asset_id == base.id)).all():
        db.add(ProjectAsset(project_id=pid, asset_id=a.id, company_id=a.company_id, added_by=auth.user.id))
    db.flush()
    _record_on_projects(db, auth, a, "created", f"{auth.user.name} added the state {display_name(a)}",
                        {"base_asset_id": str(base.id)})
    return asset_out(a)


@router.post("/projects/{project_id}/assets/{asset_id}", status_code=status.HTTP_201_CREATED)
@activity.logged
def use(project_id: uuid.UUID, asset_id: uuid.UUID, auth: Edit, db: DBDep) -> LibraryAssetOut:
    """Use a company-wide asset in this project (nothing is copied)."""
    project = load_project(db, auth, project_id)
    a = db.get(LibraryAsset, asset_id)
    if a is None or a.project_id not in (None, project.id):
        raise not_found("No such asset.")
    if use_in_project(db, project, a, auth.user.id):
        activity.record(db, auth, project.id, "added", LIBRARY_ASSET, a.id,
                        f"{auth.user.name} used the {a.kind} {display_name(a)} in this project", {})
    return asset_out(a)


@router.post("/library/assets/{asset_id}/promote")
def promote(asset_id: uuid.UUID, auth: Manage, db: DBDep) -> LibraryAssetOut:
    """Make a project asset (and its states) company-wide. Its card, pictures and locks stay as they are,
    and its project keeps using it."""
    a = load_asset(db, auth, asset_id)
    if a.project_id is None:
        raise conflict("already_company", "This asset is already in the company library.")
    if a.base_asset_id is not None:
        raise conflict("is_state", "Promote the base asset; its states come with it.")
    project = db.get(Project, a.project_id)
    family = [a] + list(db.scalars(select(LibraryAsset).where(LibraryAsset.base_asset_id == a.id)))
    try:
        with db.begin_nested():
            for x in family:
                use_in_project(db, project, x, auth.user.id)
                x.project_id = None
            db.flush()
    except IntegrityError:
        raise conflict("duplicate", f"The company library already has a {a.kind} called {a.name}.") from None
    activity.record(db, auth, project.id, "promoted", LIBRARY_ASSET, a.id,
                    f"{auth.user.name} made the {a.kind} {display_name(a)} available to every project", {})
    return asset_out(a)


# ---------------------------------------------------------------- media

def media_image(db: DB, media_id: uuid.UUID, project_id: uuid.UUID | None) -> Media:
    """An uploaded picture of `project_id`; anything else (another project's file, not a picture, no
    such id) is refused with the same message, so ids of other projects are not revealed."""
    m = db.get(Media, media_id)
    if m is None or project_id is None or m.project_id != project_id or not m.content_type.startswith("image/"):
        raise invalid("That file is not a picture in this workspace.")
    return m


def asset_media(db: DB, auth: Auth, asset: LibraryAsset, media_id: uuid.UUID) -> Media:
    """A picture an asset (or its lock) may use: one uploaded to the asset's own project; for a
    company-wide asset, one uploaded to a project that uses the asset and where the person holds the
    route's permission."""
    project_id = asset.project_id
    if project_id is None:
        m = db.get(Media, media_id)
        if m is not None and uses(db, m.project_id, asset.id):
            found = project_access(db, auth, m.project_id)
            if found is not None and (auth.permission is None or allows(found[1], auth.permission)):
                project_id = m.project_id
    return media_image(db, media_id, project_id)


# ---------------------------------------------------------------- character locks

@functools.cache
def default_tests() -> list[dict]:
    return [{"purpose": t["purpose"], "hint": t.get("hint", "")} for t in yaml.safe_load(LOCK_TESTS_FILE.read_text())]


_SECTION = re.compile(r"^##\s+(.+?)\s*$", re.M)


def section(body: str, title: str) -> str:
    """The text of a `## <title>` section of a card (up to the next `##` heading)."""
    heads = list(_SECTION.finditer(body or ""))
    for i, m in enumerate(heads):
        if m.group(1).strip().lower() == title.lower():
            end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
            return body[m.end():end].strip()
    return ""


class LockTestOut(BaseModel):
    idx: int
    purpose: str
    hint: str
    media_id: uuid.UUID | None
    origin: str
    verdict: str
    note: str | None
    judged_by: uuid.UUID | None
    judged_at: dt.datetime | None


class LockOut(BaseModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    n: int
    descriptor: str
    plate_media_id: uuid.UUID | None
    based_on_card_version: uuid.UUID | None
    state: str
    held_at: dt.datetime | None
    created_by: uuid.UUID | None
    created_at: dt.datetime
    tests: list[LockTestOut]
    notes: list[str] = Field(description="Notes of failed tests, shown on the lock.")


def lock_out(db: DB, lock: CharacterLock) -> LockOut:
    tests = db.scalars(select(LockTest).where(LockTest.lock_id == lock.id).order_by(LockTest.idx)).all()
    return LockOut(id=lock.id, asset_id=lock.asset_id, n=lock.n, descriptor=lock.descriptor,
                   plate_media_id=lock.plate_media_id, based_on_card_version=lock.based_on_card_version,
                   state=lock.state, held_at=lock.held_at, created_by=lock.created_by, created_at=lock.created_at,
                   tests=[LockTestOut(idx=t.idx, purpose=t.purpose, hint=t.hint, media_id=t.media_id, origin=t.origin,
                                  verdict=t.verdict, note=t.note, judged_by=t.judged_by, judged_at=t.judged_at)
                          for t in tests],
                   notes=[f"{t.purpose}: {t.note}" for t in tests if t.verdict == "fail" and t.note])


def load_lock(db: DB, auth: Auth, lock_id: uuid.UUID) -> tuple[CharacterLock, LibraryAsset]:
    lock = db.get(CharacterLock, lock_id)
    if lock is None:
        raise not_found("No such lock.")
    return lock, load_asset(db, auth, lock.asset_id)


@router.get("/library/assets/{asset_id}/locks")
def list_locks(asset_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[LockOut]:
    a = load_asset(db, auth, asset_id)
    rows = db.scalars(select(CharacterLock).where(CharacterLock.asset_id == a.id).order_by(CharacterLock.n)).all()
    return [lock_out(db, x) for x in rows]


@router.get("/library/assets/{asset_id}/lock")
def current_lock(asset_id: uuid.UUID, auth: ItemView, db: DBDep) -> LockOut:
    """The held lock: its descriptor word for word and its plate, for prompts and references."""
    a = load_asset(db, auth, asset_id)
    lock = held_lock(db, a.id)
    if lock is None:
        raise not_found("This character has no held lock yet.")
    return lock_out(db, lock)


class LockIn(BaseModel):
    descriptor: str = Field(default="", max_length=20_000,
                            description="Left empty: prefilled from the approved card's Look section.")
    plate_media_id: uuid.UUID | None = None


@router.post("/library/assets/{asset_id}/locks", status_code=status.HTTP_201_CREATED)
def create_lock(asset_id: uuid.UUID, body: LockIn, auth: ItemEdit, db: DBDep) -> LockOut:
    """A new lock version (testing) with the default test set. Versions never change afterwards; an
    edit is a new version."""
    a = load_asset(db, auth, asset_id)
    if a.kind != "character":
        raise invalid("Only characters have locks.")
    _, card_v = card_of(db, a)
    descriptor = body.descriptor.strip()
    if not descriptor and card_v is not None:
        descriptor = section(card_v.body, "Look")
    if not descriptor:
        raise invalid("Write a descriptor (there is no approved card with a Look section to start from).")
    if body.plate_media_id is not None:
        asset_media(db, auth, a, body.plate_media_id)
    db.execute(select(LibraryAsset.id).where(LibraryAsset.id == a.id).with_for_update())
    n = (db.scalar(select(func.max(CharacterLock.n)).where(CharacterLock.asset_id == a.id)) or 0) + 1
    lock = CharacterLock(company_id=a.company_id, asset_id=a.id, n=n, descriptor=descriptor,
                         plate_media_id=body.plate_media_id, based_on_card_version=card_v.id if card_v else None,
                         created_by=auth.user.id)
    db.add(lock)
    db.flush()
    for i, t in enumerate(default_tests(), 1):
        db.add(LockTest(company_id=a.company_id, lock_id=lock.id, idx=i, purpose=t["purpose"], hint=t["hint"]))
    db.flush()
    db.refresh(lock)
    _record_on_projects(db, auth, a, "created", f"{auth.user.name} made lock v{n} of {display_name(a)}",
                        {"lock_id": str(lock.id), "n": n})
    return lock_out(db, lock)


def _test(db: DB, lock: CharacterLock, idx: int) -> LockTest:
    t = db.scalar(select(LockTest).where(LockTest.lock_id == lock.id, LockTest.idx == idx).with_for_update())
    if t is None:
        raise not_found("No such test.")
    return t


class LockTestImageIn(BaseModel):
    media_id: uuid.UUID


@router.post("/locks/{lock_id}/tests/{idx}/image")
def test_image(lock_id: uuid.UUID, idx: int, body: LockTestImageIn, auth: ItemEdit, db: DBDep) -> LockOut:
    """Put an uploaded image on a test; it waits for a verdict."""
    lock, a = load_lock(db, auth, lock_id)
    if lock.state not in ("testing", "failed"):
        raise conflict("lock_closed", f"Lock v{lock.n} is {lock.state}; make a new version to test again.")
    asset_media(db, auth, a, body.media_id)
    t = _test(db, lock, idx)
    t.media_id, t.origin, t.verdict, t.note, t.judged_by, t.judged_at = body.media_id, "uploaded", "pending", None, None, None
    _settle(db, lock)
    _record_on_projects(db, auth, a, "uploaded", f"{auth.user.name} uploaded the {t.purpose.lower()} test of "
                        f"{display_name(a)} lock v{lock.n}", {"lock_id": str(lock.id), "idx": idx})
    return lock_out(db, lock)


class VerdictIn(BaseModel):
    verdict: Literal["pass", "fail"]
    note: str | None = Field(default=None, max_length=2000)


@router.post("/locks/{lock_id}/tests/{idx}/verdict")
def verdict(lock_id: uuid.UUID, idx: int, body: VerdictIn, auth: ItemApprove, db: DBDep) -> LockOut:
    """Judge one test image. When every test passes the lock is held (and an earlier held version is
    superseded); a failed test leaves it not held, with its note shown on the lock."""
    lock, a = load_lock(db, auth, lock_id)
    db.execute(select(CharacterLock.id).where(CharacterLock.asset_id == a.id).with_for_update())
    db.refresh(lock)
    if lock.state not in ("testing", "failed"):
        raise conflict("lock_closed", f"Lock v{lock.n} is {lock.state}; make a new version to test again.")
    t = _test(db, lock, idx)
    if t.media_id is None:
        raise conflict("no_image", "Add an image to this test first.")
    note = (body.note or "").strip() or None
    if body.verdict == "fail" and not note:
        raise invalid("Say what is wrong in a note when a test fails.")
    t.verdict, t.note, t.judged_by, t.judged_at = body.verdict, note, auth.user.id, dt.datetime.now(dt.UTC)
    before = lock.state
    _settle(db, lock)
    summary = f"{auth.user.name} marked the {t.purpose.lower()} test of {display_name(a)} lock v{lock.n} {body.verdict}"
    if lock.state == "held" and before != "held":
        summary += f"; lock v{lock.n} is held"
    _record_on_projects(db, auth, a, "judged", summary, {"lock_id": str(lock.id), "idx": idx, "verdict": body.verdict,
                                                         "state": lock.state})
    return lock_out(db, lock)


def _settle(db: DB, lock: CharacterLock) -> None:
    """Set a testing/failed lock's state from its tests: all pass → held (superseding the old held
    version), any fail → failed, else testing."""
    db.flush()
    verdicts = db.scalars(select(LockTest.verdict).where(LockTest.lock_id == lock.id)).all()
    if verdicts and all(v == "pass" for v in verdicts):
        db.execute(update(CharacterLock).where(CharacterLock.asset_id == lock.asset_id, CharacterLock.state == "held",
                                               CharacterLock.id != lock.id).values(state="superseded"))
        db.flush()
        lock.state, lock.held_at = "held", dt.datetime.now(dt.UTC)
    elif any(v == "fail" for v in verdicts):
        lock.state = "failed"
    else:
        lock.state = "testing"
    db.flush()

