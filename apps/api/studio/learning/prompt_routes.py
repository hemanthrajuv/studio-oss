# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prompt library endpoints by key: list and filter, detail (library and company versions, diffs, stats, history),
new candidate version, promote (needs a winning eval run on the current rubric) and roll back."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from studio import library
from studio.deps import Auth, DBDep, require
from studio.learning import library_service as svc
from studio.learning.perms import LEARNING_VIEW, PROMPTS_EDIT, PROMPTS_PROMOTE

router = APIRouter(tags=["prompts"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]
PromptsEdit = Annotated[Auth, Depends(require(PROMPTS_EDIT, project_param=None))]
PromptsPromote = Annotated[Auth, Depends(require(PROMPTS_PROMOTE, project_param=None))]


class VersionRef(BaseModel):
    id: str
    label: str
    origin: str


class PromptRow(BaseModel):
    key: str
    title: str
    scenario: str | None
    model_families: list[str]
    library_live: int | None
    live: VersionRef
    candidates: list[VersionRef]
    uses: int
    approval_rate: float | None


class Stats(BaseModel):
    uses: int
    approved: int
    rejected: int
    approval_rate: float | None
    eval: dict[str, Any] | None


class VersionOut(BaseModel):
    id: str
    label: str
    origin: str
    status: str
    text: str
    variables: list[str]
    why: str
    source: str
    source_ref: str | None
    created_at: str
    created_by: str | None
    previous_label: str | None
    diff: list[str]
    stats: Stats


class PromptDetail(BaseModel):
    key: str
    title: str
    scenario: str | None
    model_families: list[str]
    live: VersionRef
    live_at: str | None
    versions: list[VersionOut]
    history: list[dict[str, Any]]


class NewVersion(BaseModel):
    text: str = Field(min_length=1, max_length=svc.MAX_TEXT)
    why: str = Field("", max_length=2000)
    base_version_id: str | None = None


def _refused(e: svc.Refused) -> JSONResponse:
    return JSONResponse({"detail": e.message, "error": e.code}, status_code=e.status)


def _prompt(key: str) -> library.Prompt:
    try:
        return library.current().prompt(key)
    except library.LibraryKeyMissing:
        raise HTTPException(404, "No prompt with that key.") from None


@router.get("/prompts")
def list_prompts(auth: LearningView, db: DBDep, scenario: str | None = None,
                 model: str | None = None) -> list[PromptRow]:
    lib = library.current()
    rows, lives = [], {}
    for p in sorted(lib.prompts.values(), key=lambda p: p.key):
        if scenario and p.scenario_key != scenario:
            continue
        if model and model not in p.model_families:
            continue
        vs = svc.versions(db, lib, p.key)
        live = next(v for v in vs if v.status == "live")
        lives[p.key] = live.id
        rows.append((p, vs, live))
    st = svc.stats(db, list(lives.values()))
    out = []
    for p, vs, live in rows:
        lib_live = [v.number for v in lib.prompt_versions.get(p.key, []) if v.status == "live"]
        out.append(PromptRow(
            key=p.key, title=p.title, scenario=p.scenario_key, model_families=list(p.model_families),
            library_live=lib_live[-1] if lib_live else None,
            live=VersionRef(id=live.id, label=live.label, origin=live.origin),
            candidates=[VersionRef(id=v.id, label=v.label, origin=v.origin) for v in vs if v.status == "candidate"],
            uses=st[live.id]["uses"], approval_rate=st[live.id]["approval_rate"]))
    return out


def _detail(db, key: str) -> PromptDetail:
    lib = library.current()
    p = _prompt(key)
    ptr = svc.pointer(db, lib, key)
    vs = svc.versions(db, lib, key, ptr)
    st = svc.stats(db, [v.id for v in vs])
    live = next(v for v in vs if v.status == "live")
    out = []
    for v in vs:
        prev = svc.previous(vs, v)
        out.append(VersionOut(
            id=v.id, label=v.label, origin=v.origin, status=v.status, text=v.text, variables=v.variables,
            why=v.why, source=v.source, source_ref=v.source_ref, created_at=v.created_at, created_by=v.created_by,
            previous_label=prev.label if prev else None, diff=svc.diff(prev.text, v.text) if prev else [],
            stats=Stats(**st[v.id])))
    return PromptDetail(key=p.key, title=p.title, scenario=p.scenario_key, model_families=list(p.model_families),
                        live=VersionRef(id=live.id, label=live.label, origin=live.origin),
                        live_at=ptr.live_at.isoformat() if ptr.live_at else None,
                        versions=list(reversed(out)), history=svc.history(db, lib, key, vs))


@router.get("/prompts/{key}")
def get_prompt(key: str, auth: LearningView, db: DBDep) -> PromptDetail:
    return _detail(db, key)


@router.post("/prompts/{key}/versions", status_code=201, responses={409: {}, 422: {}})
def new_version(key: str, body: NewVersion, auth: PromptsEdit, db: DBDep) -> VersionOut:
    _prompt(key)
    try:
        v = svc.create_version(db, auth.company_id, key, body.text, body.why,
                               base_version_id=body.base_version_id, by=auth.user_id)
    except svc.Refused as e:
        return _refused(e)
    return next(x for x in _detail(db, key).versions if x.id == v.id)


class PromoteIn(BaseModel):
    uncalibrated_ack: bool = False  # the promoter accepts an uncalibrated judge (evals-and-arena checks)


@router.post("/prompts/{key}/versions/{version_id}/promote", responses={409: {}})
def promote(key: str, version_id: str, auth: PromptsPromote, db: DBDep,
            body: PromoteIn | None = None) -> PromptDetail:
    _prompt(key)
    extras = {"uncalibrated_ack": bool(body and body.uncalibrated_ack), "by": auth.user_id}
    try:
        svc.promote(db, auth.company_id, key, version_id, by=auth.user_id, extras=extras)
    except svc.Refused as e:
        return _refused(e)
    return _detail(db, key)


@router.post("/prompts/{key}/rollback", responses={409: {}})
def rollback(key: str, auth: PromptsPromote, db: DBDep) -> PromptDetail:
    _prompt(key)
    try:
        svc.rollback(db, auth.company_id, key, by=auth.user_id)
    except svc.Refused as e:
        return _refused(e)
    return _detail(db, key)
