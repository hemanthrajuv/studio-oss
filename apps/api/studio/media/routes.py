# SPDX-License-Identifier: AGPL-3.0-or-later
"""Project assets: upload, list, signed URL; and /media/{signed} serving."""
from __future__ import annotations

import datetime as dt
import hashlib
import time
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import func, select

from studio.config import get_settings
from studio.db import set_company
from studio.db.models import Asset
from studio.deps import Auth, DBDep, load_project, not_found, require, user_companies
from studio.media import signing, sniff
from studio.people import shares
from studio.people.item_types import ASSET
from studio.projects import activity
from studio.media.store import get_store
from studio.schemas import AssetOut, MediaUrl

router = APIRouter(tags=["media"])

AssetRead = Annotated[Auth, Depends(require("projects.view"))]
AssetWrite = Annotated[Auth, Depends(require("content.edit"))]
CHUNK = 1 << 20


def _scan(f) -> tuple[int, str, bytes]:
    """Size, sha256 and first bytes of an uploaded file, reading it once."""
    f.seek(0)
    h, size, head = hashlib.sha256(), 0, b""
    limit = get_settings().max_upload_bytes
    for chunk in iter(lambda: f.read(CHUNK), b""):
        if not head:
            head = chunk[: sniff.SNIFF_BYTES]
        size += len(chunk)
        if size > limit:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE,
                                f"The file is larger than the {limit // (1 << 20)} MB limit.")
        h.update(chunk)
    f.seek(0)
    return size, h.hexdigest(), head


@router.post("/projects/{project_id}/assets", status_code=status.HTTP_201_CREATED, response_model=AssetOut,
             responses={413: {"description": "Too large"}, 415: {"description": "Type not allowed"}})
@activity.logged
def upload_asset(project_id: uuid.UUID, auth: AssetWrite, db: DBDep,
                 file: Annotated[UploadFile, File(description="The media file.")]) -> Asset:
    """Store a file in the project. Its type is decided from its bytes; the name must agree."""
    project = load_project(db, auth, project_id)
    size, digest, head = _scan(file.file)
    if size == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The file is empty.")
    from studio.security import ratelimit  # open-source-release 4.2: uploads per person
    ratelimit.check_upload(db, auth.user.id, size)

    def read_all() -> bytes:
        file.file.seek(0)
        data = file.file.read(20 << 20)
        file.file.seek(0)
        return data

    content_type = sniff.decide(file.filename or "", head, complete=size <= len(head), read_all=read_all)
    if content_type is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            "This file type isn't supported, or its contents don't match its name.")
    asset_id = uuid.uuid4()
    key = f"{project.company_id}/{project.id}/{asset_id}"
    store = get_store()
    store.put_stream(key, file.file, content_type)
    try:
        asset = Asset(id=asset_id, company_id=project.company_id, project_id=project.id, key=key,
                      filename=(file.filename or "upload")[:255], content_type=content_type, size=size,
                      sha256=digest, created_by=auth.user.id)
        db.add(asset)
        db.flush()
        db.refresh(asset)
        activity.record(db, auth, project.id, "uploaded", "asset", asset.id,
                        f"{auth.user.name} uploaded {asset.filename}",
                        {"content_type": content_type, "size": size})
    except Exception:
        store.delete(key)
        raise
    return asset


@router.get("/projects/{project_id}/assets", response_model=list[AssetOut])
def list_assets(project_id: uuid.UUID, auth: AssetRead, db: DBDep) -> list[Asset]:
    project = load_project(db, auth, project_id)
    assets = list(db.scalars(select(Asset).where(Asset.project_id == project.id)
                             .order_by(Asset.created_at.desc())))
    seen = shares.visible(db, auth, project.id, ASSET, [a.id for a in assets])  # guests: shared only
    return [a for a in assets if a.id in seen]


def load_asset(db, auth: Auth, asset_id: uuid.UUID) -> Asset:
    """An asset in a project the person may see; 404 otherwise."""
    for company_id in [auth.company_id] + [c for c in user_companies(db, auth.user.id) if c != auth.company_id]:
        if company_id is None:
            continue
        set_company(db, company_id)
        asset = db.get(Asset, asset_id)
        if asset is not None:
            load_project(db, auth, asset.project_id)  # membership of the project's organisation
            if not shares.can_see(db, auth, asset.project_id, ASSET, asset.id):
                break  # a guest asking for an item not shared with them
            return asset
    raise not_found("Asset not found.")


@router.get("/assets/{asset_id}/url", response_model=MediaUrl)
def asset_url(asset_id: uuid.UUID, auth: AssetRead, db: DBDep) -> MediaUrl:
    """A same-origin URL for the file, valid for one hour."""
    asset = load_asset(db, auth, asset_id)
    url, expires = signing.sign(asset.id)
    return MediaUrl(url=url, expires_at=dt.datetime.fromtimestamp(expires, dt.UTC))


@router.get("/media/{token}", response_class=Response,
            responses={200: {"description": "The file"}, 302: {"description": "Redirect to the object store"},
                       403: {"description": "Expired or altered link"}})
def media(token: str, db: DBDep):
    """Serve the file a signed URL names. The signature is the authorisation; no session needed."""
    ok = signing.verify(token)
    if ok is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This link has expired or is not valid.")
    asset_id, expires = ok
    row = db.execute(select(func.asset_for_media(asset_id).table_valued(
        "company_id", "key", "content_type", "size", "filename"))).first()
    if row is None:
        raise not_found("File not found.")
    remaining = max(1, int(expires - time.time()))
    store = get_store()
    path = store.local_path(row.key)
    if path is None:
        if get_settings().objects_backend == "local":
            raise not_found("File not found.")
        return RedirectResponse(store.url(row.key, expires=remaining), status.HTTP_302_FOUND)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": f"private, max-age={remaining}",
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(row.filename)}",
    }
    return FileResponse(path, media_type=row.content_type, headers=headers)
