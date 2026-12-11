# SPDX-License-Identifier: AGPL-3.0-or-later
"""Craft index endpoints: installed packs, one entry, full-text search, and reload (owner).

The index is rebuilt only from the pack files (`packs_loader.load`); these routes read it. Entry text is
shown as data; nothing in a pack is executed.
"""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select, text

from studio.deps import Auth, AuthDep, DBDep, not_found, require
from studio.learning import packs_loader
from studio.learning.models import PackEntry, PackInstalled

router = APIRouter(tags=["packs"])
WorkspaceManage = Annotated[Auth, Depends(require("workspace.manage", project_param=None))]


class PackOut(BaseModel):
    name: str
    version: str | None
    licence: str | None
    status: str
    error: str | None
    entries: int
    loaded_at: dt.datetime


class EntryOut(BaseModel):
    pack: str
    pack_version: str
    entry_id: str
    kind: str
    title: str
    licence: str
    sources: list[dict[str, Any]]
    body: dict[str, Any]


class SearchHit(BaseModel):
    pack: str
    entry_id: str
    kind: str
    title: str
    licence: str
    snippet: str
    sources: list[dict[str, Any]]
    rank: float


class ReloadOut(BaseModel):
    packs: list[PackOut]
    entries: int
    presets: int
    error: str | None


def _pack_out(p: Any) -> PackOut:
    return PackOut(name=p.name, version=p.version, licence=p.licence, status=p.status, error=p.error,
                   entries=p.entries, loaded_at=p.loaded_at)


@router.get("/packs")
def list_packs(auth: AuthDep, db: DBDep) -> list[PackOut]:
    """Every pack found at the last load, valid or not (an invalid one carries its error)."""
    packs_loader.reload_if_changed()
    return [_pack_out(p) for p in db.scalars(select(PackInstalled).order_by(PackInstalled.name))]


@router.get("/packs/search", openapi_extra={"x-agent-tool": {"name": "search_packs", "kind": "read", "summary": "Search the craft packs for “{q}”"}})
def search(auth: AuthDep, db: DBDep, q: Annotated[str, Query(min_length=1, max_length=200)],
           kind: str | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20) -> list[SearchHit]:
    """Full-text search over every installed entry (title, text, phrases, criteria), best match first."""
    packs_loader.reload_if_changed()
    query = func.websearch_to_tsquery(text("'english'"), q)
    rank = func.ts_rank(PackEntry.search, query)
    snippet = func.ts_headline(text("'english'"), PackEntry.search_text, query,
                               text("'MaxWords=24, MinWords=8, StartSel=«, StopSel=»'"))
    stmt = (select(PackEntry, rank.label("rank"), snippet.label("snippet"))
            .where(PackEntry.search.op("@@")(query)))
    if kind:
        stmt = stmt.where(PackEntry.kind == kind)
    rows = db.execute(stmt.order_by(rank.desc(), PackEntry.pack, PackEntry.entry_id).limit(limit)).all()
    return [SearchHit(pack=e.pack, entry_id=e.entry_id, kind=e.kind, title=e.title, licence=e.licence,
                      snippet=s, sources=list(e.sources or []), rank=float(r)) for e, r, s in rows]


@router.get("/packs/{name}/entries/{entry_id}", openapi_extra={"x-agent-tool": {"name": "get_pack_entry", "kind": "read", "summary": "Open pack entry {name}/{entry_id}"}})
def get_entry(name: str, entry_id: str, auth: AuthDep, db: DBDep) -> EntryOut:
    e = db.get(PackEntry, (name, entry_id))
    if e is None:
        raise not_found("Entry not found.")
    return EntryOut(pack=e.pack, pack_version=e.pack_version, entry_id=e.entry_id, kind=e.kind, title=e.title,
                    licence=e.licence, sources=list(e.sources or []), body=dict(e.body or {}))


@router.post("/packs/reload")
def reload_packs(auth: WorkspaceManage, db: DBDep) -> ReloadOut:
    """Re-read the packs folder and rebuild the craft index and preset chips (owner)."""
    r = packs_loader.load()
    rows = list(db.scalars(select(PackInstalled).order_by(PackInstalled.name)))
    return ReloadOut(packs=[_pack_out(p) for p in rows], entries=r.entries, presets=r.presets, error=r.error)
