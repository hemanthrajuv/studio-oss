# SPDX-License-Identifier: AGPL-3.0-or-later
"""Arena routes (evals-and-arena 5.1-5.4). Every pool, battle, vote and reveal is limited to projects where the
caller holds `arena.vote` (visible_projects); a pool elsewhere is 404."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from studio.arena import service
from studio.deps import Auth, DBDep, require
from studio.evals.perms import ARENA_MANAGE, ARENA_VOTE
from studio.evals.routes import refused
from studio.learning import evals

router = APIRouter(tags=["arena"])
Vote = Annotated[Auth, Depends(require(ARENA_VOTE, project_param=None))]
Manage = Annotated[Auth, Depends(require(ARENA_MANAGE, project_param=None))]


def seen(db, auth) -> set:
    from studio.learning.trace_routes import visible_projects
    return visible_projects(db, auth, ARENA_VOTE)


class PoolIn(BaseModel):
    source: str = Field(pattern="^(eval_run|take_pair)$")
    source_ref: str = Field(max_length=80)
    title: str | None = Field(default=None, max_length=200)
    scenario_key: str | None = Field(default=None, max_length=120)


@router.post("/arena/pools", status_code=201)
def create_pool(body: PoolIn, db: DBDep, auth: Manage):
    try:
        return service.create_pool(db, auth, source=body.source, source_ref=body.source_ref, projects=seen(db, auth),
                                   title=body.title,
                                   subject=("scenario", body.scenario_key) if body.scenario_key else None)
    except evals.Refused as e:
        return refused(e)


class PoolPatch(BaseModel):
    status: str = Field(pattern="^closed$")


@router.patch("/arena/pools/{pool_id}")
def patch_pool(pool_id: str, body: PoolPatch, db: DBDep, auth: Manage):
    try:
        return service.close(db, pool_id, seen(db, auth))
    except evals.Refused as e:
        return refused(e)


@router.get("/arena/pools")
def list_pools(db: DBDep, auth: Vote):
    return service.list_pools(db, auth, seen(db, auth))


@router.get("/arena/pools/{pool_id}")
def get_pool(pool_id: str, db: DBDep, auth: Vote):
    try:
        return service.pool_out(db, auth, pool_id, seen(db, auth))
    except evals.Refused as e:
        return refused(e)


@router.get("/arena/next")
def next_battle(pool: str, db: DBDep, auth: Vote):
    try:
        b = service.next_battle(db, auth, pool, seen(db, auth))
    except evals.Refused as e:
        return refused(e)
    return b if b is not None else Response(status_code=204)


@router.get("/arena/battles/{battle_id}/media/{side}")
def battle_media(battle_id: str, side: str, db: DBDep, auth: Vote):
    try:
        data, ctype = service.media(db, auth, battle_id, side, seen(db, auth))
    except evals.Refused as e:
        return refused(e)
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, no-store",
                                                     "X-Content-Type-Options": "nosniff",
                                                     "Content-Disposition": "inline"})


class ArenaVoteIn(BaseModel):
    choice: str = Field(pattern="^(left|right|skip|both_bad)$")
    reason_code: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)
    seconds: int | None = Field(default=None, ge=0, le=86400)


@router.post("/arena/battles/{battle_id}/vote", status_code=201)
def vote(battle_id: str, body: ArenaVoteIn, db: DBDep, auth: Vote):
    try:
        return service.vote(db, auth, battle_id, seen(db, auth), choice=body.choice, reason_code=body.reason_code,
                            note=body.note, seconds=body.seconds)
    except evals.Refused as e:
        return refused(e)


@router.get("/arena/battles/{battle_id}")
def reveal(battle_id: str, db: DBDep, auth: Vote):
    try:
        return service.reveal(db, auth, battle_id, seen(db, auth))
    except evals.Refused as e:
        return refused(e)


class ScenarioQuoteIn(BaseModel):
    scenario_key: str = Field(max_length=120)
    project_id: str
    models: list[str] = Field(min_length=2, max_length=6)
    eval_set: str | None = Field(default=None, max_length=200)


@router.post("/arena/scenario-quote")
def scenario_quote(body: ScenarioQuoteIn, db: DBDep, auth: Manage):
    """A quoted variant run of the scenario's prompt on 2-6 models; start it with POST /evals/runs, then make a
    pool from the run with POST /arena/pools {source: eval_run, source_ref: run id, scenario_key}."""
    from studio.evals.routes import _project
    from studio.learning.perms import EVALS_RUN
    from studio.people.permissions import allows
    try:
        p = _project(db, auth, body.project_id)
        if not allows(auth.project_role or auth.role, EVALS_RUN):
            return refused(evals.Refused("forbidden", "Comparing models needs evals.run.", 403))
        return service.scenario_quote(db, auth, scenario_key=body.scenario_key, project_id=p.id,
                                      models=body.models, eval_set=body.eval_set)
    except evals.Refused as e:
        return refused(e)
