# SPDX-License-Identifier: AGPL-3.0-or-later
"""Salvage and blocking routes (takes-and-edits design, "Endpoints").

GET  /takes/{id}/salvage                  projects.view    the menu: ladder order and source, costs, flip blocks
POST /takes/{id}/salvage/insert           takes.edit       cover a range with a new shot {code}-ins{n} after it
POST /takes/{id}/salvage/{op}             takes.edit       retrim, punch_in, flip: a derived take, no quote
POST /takes/{id}/salvage/reseed/quote     generation.run   {t}: the frame at t as a keyframe (free job);
                                                           {keyframe_id}: a pair quote from that frame
POST /takes/{id}/salvage/reroll/quote     generation.run   a pair quote from the take's keyframe, new seeds
POST /shots/{id}/blocking                 generation.run   draft blocking (a revision with parent_run_id + note)
GET  /shots/{id}/blocking                 projects.view    every blocking run of the shot, newest first
GET  /blocking-runs/{id}                  projects.view    one run: script, notes, state, render, reference
PUT  /blocking-runs/{id}/script           generation.run   a hand-edited script as a new version
POST /blocking-runs/{id}/run              generation.run   render a scripted version in the sandbox
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import perms as gen_perms
from studio.generation.keyframe_routes import KeyframeOut, k_out
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.people import shares
from studio.preproduction.registrations import SHOT
from studio.preproduction.shots import ShotOut, shot_out
from studio.projects import activity
from studio.takes import blocking, perms, salvage
from studio.takes.models import BlockingRun, Take

router = APIRouter(tags=["takes"])

ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(perms.TAKES_EDIT, project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]


def _shot(db, auth: Auth, shot_id: uuid.UUID):
    from studio.preproduction.shots import load_shot
    return load_shot(db, auth, shot_id)


def _take(db, auth: Auth, take_id: uuid.UUID) -> tuple[Take, Any, Any]:
    t = db.get(Take, take_id)
    if t is None:
        raise not_found("No such take.")
    project = load_project(db, auth, t.project_id)
    shot = _shot(db, auth, t.shot_id)  # a client sees takes only of shots shared with them
    return t, shot, project


# --- salvage --------------------------------------------------------------------------------------

class SalvageIn(BaseModel):
    in_s: float | None = Field(None, ge=0, description="retrim: first second kept")
    out_s: float | None = Field(None, gt=0, description="retrim: second the take ends")
    scale: float | None = Field(None, gt=1, le=4, description="punch_in: 1.3 keeps 1/1.3 of the frame")
    cx: float = Field(0.5, ge=0, le=1, description="punch_in: centre across, 0 left .. 1 right")
    cy: float = Field(0.5, ge=0, le=1, description="punch_in: centre down, 0 top .. 1 bottom")


class TakeOut(BaseModel):
    id: uuid.UUID
    shot_id: uuid.UUID
    n: int
    slot: str | None
    relation: str
    parent_take_id: uuid.UUID | None
    state: str
    media_id: uuid.UUID | None
    duration_s: float | None
    ops: dict[str, Any]
    warnings: list[Any]
    error: str | None
    run_id: uuid.UUID | None
    created_at: dt.datetime


def take_out(t: Take) -> TakeOut:
    return TakeOut(id=t.id, shot_id=t.shot_id, n=t.n, slot=t.slot, relation=t.relation,
                   parent_take_id=t.parent_take_id, state=t.state, media_id=t.media_id,
                   duration_s=float(t.duration_s) if t.duration_s is not None else None, ops=t.ops or {},
                   warnings=t.warnings or [], error=t.error, run_id=t.run_id, created_at=t.created_at)


class SalvageStarted(BaseModel):
    take: TakeOut
    job_id: uuid.UUID


@router.get("/takes/{take_id}/salvage")
def salvage_menu(take_id: uuid.UUID, auth: ItemView, db: DBDep) -> dict[str, Any]:
    take, shot, _ = _take(db, auth, take_id)
    return salvage.menu(db, take, shot).as_dict() | {"take_id": str(take.id)}


class InsertIn(BaseModel):
    in_s: float = Field(ge=0, description="First covered second of the take")
    out_s: float = Field(gt=0, description="Second the covered range ends")
    action: str = Field(min_length=1, max_length=500, description="What the insert shows")


class InsertOut(BaseModel):
    shot: ShotOut
    take_id: uuid.UUID
    insert_range: dict[str, Any]


@router.post("/takes/{take_id}/salvage/insert", status_code=status.HTTP_201_CREATED)
@activity.logged
def insert_shot(take_id: uuid.UUID, body: InsertIn, auth: ItemEdit, db: DBDep) -> InsertOut:
    """Cover a few bad seconds with a new planned shot placed right after this one; it is generated
    through the normal keyframe and take path (each quoted then)."""
    take, shot, project = _take(db, auth, take_id)
    new = salvage.insert_shot(db, auth, take=take, shot=shot, project=project, in_s=body.in_s, out_s=body.out_s,
                              action=body.action)
    info = salvage.insert_info(db, new.id)
    activity.record(db, auth, project.id, "salvaged", perms.TAKE, take.id,
                    f"{auth.user.name} covered {body.in_s:g}–{body.out_s:g} s of {shot.code} take "
                    f"{take.n}{take.slot or ''} with insert shot {new.code}",
                    {"op": "insert", "shot_id": str(new.id), "code": new.code, "range": info["insert_range"]})
    activity.record(db, auth, project.id, "created", SHOT, new.id,
                    f"{auth.user.name} added insert shot {new.code} after {shot.code}",
                    {"insert_for_take_id": str(take.id)})
    return InsertOut(shot=shot_out(new), take_id=take.id, insert_range=info["insert_range"])


@router.post("/takes/{take_id}/salvage/{op}", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def run_salvage(take_id: uuid.UUID, op: str, body: SalvageIn, auth: ItemEdit, db: DBDep) -> SalvageStarted:
    take, shot, project = _take(db, auth, take_id)
    if op not in salvage.FREE_OPS:
        raise salvage.invalid(f"{op} is not a free salvage op (retrim, punch_in, flip).")
    params = body.model_dump(exclude_none=True)
    if op == "retrim" and ("in_s" not in params or "out_s" not in params):
        raise salvage.invalid("Retrim needs in_s and out_s.")
    if op == "punch_in" and "scale" not in params:
        raise salvage.invalid("Punch-in needs a scale.")
    new, job = salvage.start(db, take=take, shot=shot, op=op, params=params, by=auth.user.id)
    activity.record(db, auth, project.id, "salvaged", perms.TAKE, new.id,
                    f"{auth.user.name} made take {new.n} of {shot.code} by {op.replace('_', '-')}",
                    {"source_take_id": str(take.id), "op": op})
    return SalvageStarted(take=take_out(new), job_id=job.id)


class PaidSalvageIn(BaseModel):
    t: float | None = Field(None, ge=0, description="re-seed step 1: seconds into the take of the good frame")
    keyframe_id: uuid.UUID | None = Field(None, description="re-seed step 2: the frame keyframe step 1 made")
    tier: Literal["draft", "final"] = "draft"
    model_id: str | None = None
    seed: int | None = Field(None, ge=0, lt=2**31 - 1)
    prompt: str | None = Field(None, max_length=4000)
    chips: list[str] | None = None
    via: str = "app"


class PaidSalvageOut(BaseModel):
    quote: QuoteOut | None = Field(None, description="The pair quote; null while the frame is being taken")
    pair: Any = Field(None, description="The quoted pair (takes A and B run after a yes)")
    started: bool = Field(False, description="True when the quote was free and its runs were queued at once")
    keyframe: KeyframeOut | None = Field(None, description="re-seed: the frame keyframe")
    job_id: uuid.UUID | None = Field(None, description="re-seed step 1: the frame job")


def _quote_paid(db, auth: Auth, project, shot, take: Take, k, body: PaidSalvageIn, relation: str) -> PaidSalvageOut:
    from studio.takes import video
    from studio.takes.video_routes import pair_out
    q, pair = video.quote_pair(db, auth, project, shot, k, tier=body.tier, model_id=body.model_id, seed=body.seed,
                               relation=relation, typed_prompt=body.prompt, chip_keys=body.chips,
                               via=via_of(auth, body.via), context={"source_take_id": str(take.id)})
    word = "re-seed" if relation == "reseed" else "re-roll"
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to {word} {shot.code} take {take.n}{take.slot or ''} as a "
                    f"{body.tier} pair", {"shot_id": str(shot.id), "pair_id": str(pair.id), "op": relation,
                                          "source_take_id": str(take.id), "keyframe_id": str(k.id),
                                          "total_usd": str(q.total_usd)})
    return PaidSalvageOut(quote=quote_out(db, auth, q), pair=pair_out(db, pair, shot.chosen_take_id).model_dump(mode="json"),
                          started=q.state == "accepted", keyframe=k_out(k, shot.chosen_keyframe_id))


@router.post("/takes/{take_id}/salvage/reseed/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def reseed(take_id: uuid.UUID, body: PaidSalvageIn, response: Response, auth: ItemRun, db: DBDep) -> PaidSalvageOut:
    """Re-seed from a good frame, in two steps. With `t`: the frame at t becomes a keyframe of this shot (a
    free frame job, 202; poll the keyframe). With `keyframe_id`: a pair quote from that frame (201); the
    pair runs after a yes on the quote."""
    take, shot, project = _take(db, auth, take_id)
    if (body.t is None) == (body.keyframe_id is None):
        raise salvage.invalid("Give t (take the frame) or keyframe_id (quote from it), not both.")
    if body.t is not None:
        k, job = salvage.reseed_frame(db, take=take, shot=shot, t=body.t, by=auth.user.id)
        activity.record(db, auth, project.id, "made", gen_perms.KEYFRAME, k.id,
                        f"{auth.user.name} took the frame at {body.t:g} s of {shot.code} take {take.n}"
                        f"{take.slot or ''} to re-seed from", {"source_take_id": str(take.id), "t": body.t})
        response.status_code = status.HTTP_202_ACCEPTED
        return PaidSalvageOut(keyframe=k_out(k, shot.chosen_keyframe_id), job_id=job.id)
    k = salvage.reseed_keyframe(db, take=take, shot=shot, keyframe_id=body.keyframe_id)
    return _quote_paid(db, auth, project, shot, take, k, body, "reseed")


@router.post("/takes/{take_id}/salvage/reroll/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def reroll(take_id: uuid.UUID, body: PaidSalvageIn, auth: ItemRun, db: DBDep) -> PaidSalvageOut:
    """Re-roll: a new pair quote from the keyframe this take was animated from, with new seeds."""
    take, shot, project = _take(db, auth, take_id)
    if body.t is not None or body.keyframe_id is not None:
        raise salvage.invalid("A re-roll starts from the take's own keyframe; t and keyframe_id are for re-seed.")
    k = salvage.reroll_keyframe(db, take=take)
    if body.seed is None and take.seed is not None:
        import random
        while True:  # new seeds: neither A's nor B's seed again
            seed = random.SystemRandom().randrange(1, 2**31 - 2)
            if abs(seed - take.seed) > 1:
                break
        body = body.model_copy(update={"seed": seed})
    return _quote_paid(db, auth, project, shot, take, k, body, "reroll")


# --- blocking -------------------------------------------------------------------------------------

class BlockingIn(BaseModel):
    note: str | None = Field(None, max_length=2000, description="What to change, for a revision.")
    parent_run_id: uuid.UUID | None = None
    max_cost_usd: float | None = Field(None, ge=0, description="Ceiling for the script-writing model call.")


class ScriptIn(BaseModel):
    script: str = Field(..., min_length=1, max_length=64 * 1024)
    note: str | None = Field(None, max_length=2000)


class BlockingOut(BaseModel):
    id: uuid.UUID
    shot_id: uuid.UUID
    n: int
    parent_run_id: uuid.UUID | None
    note: str
    origin: str
    state: str
    script: str
    notes: str
    error: str | None
    problems: list[Any]
    render_kind: str
    output_media_ids: list[uuid.UUID]
    reference_id: uuid.UUID | None
    job_id: uuid.UUID | None
    created_at: dt.datetime
    finished_at: dt.datetime | None


def _guest(auth: Auth, project_id: uuid.UUID) -> bool:
    return auth.project_id == project_id and shares.is_guest(auth.project_role)


def run_out(r: BlockingRun, guest: bool = False) -> BlockingOut:
    """A guest (client or reviewer from outside) sees the render and its state, not the script or the
    model's notes: those are the team's working material."""
    if guest:
        return BlockingOut(id=r.id, shot_id=r.shot_id, n=r.n, parent_run_id=r.parent_run_id, note="",
                           origin=r.origin, state=r.state, script="", notes="", error=None, problems=[],
                           render_kind=r.render_kind, output_media_ids=list(r.output_media_ids or []),
                           reference_id=r.reference_id, job_id=None, created_at=r.created_at,
                           finished_at=r.finished_at)
    return BlockingOut(id=r.id, shot_id=r.shot_id, n=r.n, parent_run_id=r.parent_run_id, note=r.note,
                       origin=r.origin, state=r.state, script=r.script, notes=r.notes, error=r.error,
                       problems=r.problems or [], render_kind=r.render_kind,
                       output_media_ids=list(r.output_media_ids or []), reference_id=r.reference_id,
                       job_id=r.job_id, created_at=r.created_at, finished_at=r.finished_at)


def _run(db, auth: Auth, run_id: uuid.UUID) -> tuple[BlockingRun, Any, Any]:
    r = db.get(BlockingRun, run_id)
    if r is None:
        raise not_found("No such blocking run.")
    project = load_project(db, auth, r.project_id)
    shot = _shot(db, auth, r.shot_id)
    return r, shot, project


@router.post("/shots/{shot_id}/blocking", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def draft_blocking(shot_id: uuid.UUID, body: BlockingIn, auth: ItemRun, db: DBDep) -> BlockingOut:
    from studio.writing import quote
    shot = _shot(db, auth, shot_id)
    project = load_project(db, auth, shot.project_id)
    parent = None
    if body.parent_run_id is not None:
        parent = db.get(BlockingRun, body.parent_run_id)
        if parent is None or parent.shot_id != shot.id:
            raise not_found("No such blocking run on this shot.")
        if not (body.note or "").strip():
            raise salvage.invalid("A revision needs a note saying what to change.")
    model = quote.writing_model()
    prompt = blocking.brief(blocking.shot_plan(db, shot), parent_script=parent.script if parent else None,
                            note=body.note)
    quote.check(blocking.FEATURE, model, len(blocking.SYSTEM) + len(prompt), body.max_cost_usd)
    run, _ = blocking.request(db, shot=shot, by=auth.user.id, model=model, note=body.note, parent=parent)
    activity.record(db, auth, project.id, "requested", perms.BLOCKING_RUN, run.id,
                    f"{auth.user.name} asked for blocking v{run.n} of {shot.code}",
                    {"parent_run_id": str(parent.id) if parent else None})
    return run_out(run)


@router.get("/shots/{shot_id}/blocking")
def list_blocking(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[BlockingOut]:
    shot = _shot(db, auth, shot_id)
    load_project(db, auth, shot.project_id)
    rows = db.scalars(select(BlockingRun).where(BlockingRun.shot_id == shot.id).order_by(BlockingRun.n.desc()))
    guest = _guest(auth, shot.project_id)
    return [run_out(r, guest) for r in rows]


@router.get("/blocking-runs/{run_id}")
def get_blocking(run_id: uuid.UUID, auth: ItemView, db: DBDep) -> BlockingOut:
    r, _, project = _run(db, auth, run_id)
    return run_out(r, _guest(auth, project.id))


@router.put("/blocking-runs/{run_id}/script", status_code=status.HTTP_201_CREATED)
@activity.logged
def edit_script(run_id: uuid.UUID, body: ScriptIn, auth: ItemRun, db: DBDep) -> BlockingOut:
    source, shot, project = _run(db, auth, run_id)
    run = blocking.edit(db, source=source, script=body.script, by=auth.user.id, note=body.note)
    activity.record(db, auth, project.id, "edited", perms.BLOCKING_RUN, run.id,
                    f"{auth.user.name} edited blocking of {shot.code} as v{run.n}", {"from_run_id": str(source.id)})
    return run_out(run)


@router.post("/blocking-runs/{run_id}/run", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def run_blocking(run_id: uuid.UUID, auth: ItemRun, db: DBDep) -> BlockingOut:
    r, shot, project = _run(db, auth, run_id)
    if r.state in ("drafting", "rendering"):
        raise salvage.conflict("busy", f"Blocking v{r.n} is still {r.state}.")
    if r.state == "rendered":
        raise salvage.conflict("rendered", f"Blocking v{r.n} is already rendered; edit it to make a new version.")
    if not r.script.strip():
        raise salvage.conflict("no_script", f"Blocking v{r.n} has no script.")
    job = blocking.start_render(db, r, auth.user.id)
    if job is None:
        raise salvage.conflict("script_refused", f"Refused before running: {r.error}", problems=r.problems)
    activity.record(db, auth, project.id, "ran", perms.BLOCKING_RUN, r.id,
                    f"{auth.user.name} rendered blocking v{r.n} of {shot.code}")
    return run_out(r)
