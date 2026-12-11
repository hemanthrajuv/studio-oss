# SPDX-License-Identifier: AGPL-3.0-or-later
"""Share routes: list, share items of a project with a guest, revoke a share."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db import set_company
from studio.db.models import ProjectMember, User
from studio.deps import Auth, DBDep, load_project, not_found, require, user_companies
from studio.people.item_types import ITEM_TYPES, item_exists
from studio.people.schemas import ShareCreate, ShareOut
from studio.people.shares import Share
from studio.projects import activity

router = APIRouter(tags=["people"])

SharesManage = Annotated[Auth, Depends(require("shares.manage"))]
SharesManageItem = Annotated[Auth, Depends(require("shares.manage", project_from_item=True))]


def _title(db: DB, item_type: str, item_id: uuid.UUID) -> str:
    if item_type == "asset":
        from studio.db.models import Asset
        a = db.get(Asset, item_id)
        if a is not None:
            return f"“{a.filename}”"
    return f"a {item_type}"


def _out(db: DB, s: Share) -> ShareOut:
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_([s.user_id, s.shared_by])))}
    return ShareOut(id=s.id, project_id=s.project_id, user_id=s.user_id, user_name=names.get(s.user_id, ""),
                    item_type=s.item_type, item_id=s.item_id, shared_by=s.shared_by,
                    shared_by_name=names.get(s.shared_by), shared_at=s.shared_at, revoked_at=s.revoked_at,
                    revoked_by=s.revoked_by)


@router.get("/projects/{project_id}/shares", response_model=list[ShareOut])
def list_shares(project_id: uuid.UUID, auth: SharesManage, db: DBDep,
                include_revoked: Annotated[bool, Query()] = False) -> list[ShareOut]:
    """What has been shared with guests on this project, by whom and when."""
    project = load_project(db, auth, project_id)
    q = select(Share).where(Share.project_id == project.id)
    if not include_revoked:
        q = q.where(Share.revoked_at.is_(None))
    return [_out(db, s) for s in db.scalars(q.order_by(Share.shared_at))]


@router.post("/projects/{project_id}/shares", status_code=status.HTTP_201_CREATED, response_model=list[ShareOut],
             responses={422: {"description": "Not on the project, unknown item type, or item not in the project"}})
@activity.logged
def create_shares(project_id: uuid.UUID, body: ShareCreate, auth: SharesManage, db: DBDep) -> list[ShareOut]:
    """Share items of this project with a person who holds a role on it. Sharing an item that is
    already shared with them keeps the existing share."""
    project = load_project(db, auth, project_id)
    if db.get(ProjectMember, (project.id, body.user_id)) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Add this person to the project before sharing with them.")
    for item in body.items:
        if item.item_type not in ITEM_TYPES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Items of type {item.item_type!r} can't be shared.")
        if not item_exists(db, item.item_type, project.id, item.item_id):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"There is no {item.item_type} {item.item_id} in this project.")
    out = []
    for item in body.items:
        s = db.scalar(select(Share).where(Share.project_id == project.id, Share.user_id == body.user_id,
                                          Share.item_type == item.item_type, Share.item_id == item.item_id,
                                          Share.revoked_at.is_(None)))
        if s is None:
            s = Share(company_id=project.company_id, project_id=project.id, user_id=body.user_id,
                      item_type=item.item_type, item_id=item.item_id, shared_by=auth.user.id,
                      shared_at=dt.datetime.now(dt.UTC))
            db.add(s)
            db.flush()
            o = _out(db, s)
            activity.record(db, auth, project.id, "shared", s.item_type, s.item_id,
                            f"{auth.user.name} shared {_title(db, s.item_type, s.item_id)} with {o.user_name}",
                            {"user_id": str(s.user_id), "share_id": str(s.id)})
            out.append(o)
            continue
        out.append(_out(db, s))
    return out


def load_share(db: DB, auth: Auth, share_id: uuid.UUID) -> Share:
    for company_id in [auth.company_id] + [c for c in user_companies(db, auth.user.id) if c != auth.company_id]:
        if company_id is None:
            continue
        set_company(db, company_id)
        s = db.get(Share, share_id)
        if s is not None:
            load_project(db, auth, s.project_id)  # decides shares.manage on the share's project
            return s
    set_company(db, auth.company_id)
    raise not_found("Share not found.")


@router.post("/shares/{share_id}/revoke", response_model=ShareOut)
def revoke_share(share_id: uuid.UUID, auth: SharesManageItem, db: DBDep) -> ShareOut:
    """Revoke one share; the guest's next request for the item answers 404. Revoking twice is a no-op."""
    s = load_share(db, auth, share_id)
    if s.revoked_at is None:
        s.revoked_at, s.revoked_by = dt.datetime.now(dt.UTC), auth.user.id
        db.flush()
        o = _out(db, s)
        activity.record(db, auth, s.project_id, "revoked", s.item_type, s.item_id,
                        f"{auth.user.name} stopped sharing {_title(db, s.item_type, s.item_id)} with {o.user_name}",
                        {"user_id": str(s.user_id), "share_id": str(s.id)})
        return o
    return _out(db, s)
