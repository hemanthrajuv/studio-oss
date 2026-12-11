# SPDX-License-Identifier: AGPL-3.0-or-later
"""Video takes routes (takes-and-edits design, "Endpoints").

POST /shots/{id}/pairs/quote            generation.run   takes A and B from the shot's chosen keyframe (or keyframe_id)
POST /keyframes/{id}/pairs/quote        generation.run   the same, addressed by the keyframe (review's gated action)
GET  /shots/{id}/animate                projects.view    whether Animate is allowed, and every reason it is not
GET  /shots/{id}/takes                  projects.view    takes, pairs with their selects, the chosen take
GET  /projects/{id}/takes/summary       projects.view    per shot: chosen take and number of takes (storyboard)
GET  /takes/{id}                        projects.view    one take with its lineage, earlier and later
GET  /pairs/{id}                        projects.view    one pair: takes A and B and its selects
PUT  /pairs/{id}/selects                takes.edit       ordered ranges across A and B
POST /pairs/{id}/selects/render         takes.edit       cut the selects into a new take (no quote)
POST /shots/{id}/takes/{tid}/choose     takes.choose     the shot's chosen take
POST /takes/{id}/last-frame             takes.edit       the take's last frame as a keyframe of the next shot
POST /takes/{id}/frame                  takes.edit       the frame at t as a keyframe of the same shot
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import perms as gen_perms
from studio.generation.keyframe_routes import KeyframeOut, is_guest, k_out
from studio.generation.models import Keyframe
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.people import shares
from studio.preproduction.shots import SHOT
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.takes import perms, policy, selects, video
from studio.takes.models import Take, TakePair

router = APIRouter(tags=["takes"])

View = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(perms.TAKES_EDIT, project_param=None, project_from_item=True))]
ItemChoose = Annotated[Auth, Depends(require(perms.TAKES_CHOOSE, project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]


# --- shapes ----------------------------------------------------------------------------------------

class VideoTakeOut(BaseModel):
    id: uuid.UUID
    shot_id: uuid.UUID
    pair_id: uuid.UUID | None
    n: int
    slot: str | None
    label: str
    tier: str
    relation: str
    parent_take_id: uuid.UUID | None
    keyframe_id: uuid.UUID | None
    state: str
    error: str | None
    media_id: uuid.UUID | None
    duration_s: float | None
    fps: float | None
    width: int | None
    height: int | None
    model_id: str
    provider_id: str
    seed: int | None
    ops: dict[str, Any]
    warnings: list[Any]
    chosen: bool
    needs_look: bool
    needs_look_reasons: list[Any]
    quote_id: uuid.UUID | None
    run_id: uuid.UUID | None
    created_at: dt.datetime


class TakeLineageOut(VideoTakeOut):
    motion_prompt_typed: str
    motion_prompt_sent: str
    prompt_parts: list[dict[str, Any]]
    chips: list[dict[str, Any]]
    references: list[dict[str, Any]]
    settings: dict[str, Any]
    licence_ack: dict[str, Any] | None
    prompt_version_id: uuid.UUID | None
    keyframe: KeyframeOut | None
    earlier: list[VideoTakeOut]
    later: list[VideoTakeOut]
    trace_id: uuid.UUID | None = None  # the generation run's trace (learning-loop); None for guests
    prompt_key: str | None = None  # the library prompt and version that made it (learning-loop); None for guests
    prompt_version_label: str | None = None


class SelectOut(BaseModel):
    idx: int
    take_id: uuid.UUID
    slot: str | None
    in_s: float
    out_s: float


class PairOut(BaseModel):
    id: uuid.UUID
    shot_id: uuid.UUID
    keyframe_id: uuid.UUID
    pair_type: str
    tier: str
    state: str
    quote_id: uuid.UUID | None
    takes: list[VideoTakeOut]
    selects: list[SelectOut]
    selects_total_s: float
    created_at: dt.datetime


class ShotTakesOut(BaseModel):
    shot_id: uuid.UUID
    pair_type: str
    chosen_take_id: uuid.UUID | None
    take_count: int
    saved_by: list[str]
    reroll_count: int
    takes: list[VideoTakeOut]
    pairs: list[PairOut]


class PairQuoteIn(BaseModel):
    keyframe_id: uuid.UUID | None = Field(None, description="Leave out to animate the shot's chosen keyframe.")
    tier: Literal["draft", "final"] = "draft"
    model_id: str | None = Field(None, description="Leave out to use the project's video draft/final model.")
    seed: int | None = Field(None, ge=0, lt=2**31 - 1, description="Take A's seed; take B uses seed + 1.")
    prompt: str | None = Field(None, max_length=4000, description="Typed override of the shot's motion prompt.")
    chips: list[str] | None = None
    via: str = "app"


class PairQuoted(BaseModel):
    quote: QuoteOut
    pair: PairOut
    started: bool = Field(description="True when the quote was free and its runs were queued at once.")


class AnimateOut(BaseModel):
    allowed: bool
    keyframe_id: uuid.UUID | None
    refusals: list[dict[str, Any]]


class RangeIn(BaseModel):
    take_id: uuid.UUID
    in_s: float = Field(ge=0)
    out_s: float = Field(gt=0)


class SelectsIn(BaseModel):
    ranges: list[RangeIn] = Field(min_length=1, max_length=selects.MAX_RANGES)


class Started(BaseModel):
    take: VideoTakeOut
    job_id: uuid.UUID


class ChooseOut(BaseModel):
    take: VideoTakeOut
    saved_by: list[str]
    reroll_count: int


class LastFrameIn(BaseModel):
    shot_id: uuid.UUID | None = Field(None, description="Leave out for the next shot in film order.")


class FrameIn(BaseModel):
    t: float = Field(ge=0, description="Seconds into the take.")


class FrameStarted(BaseModel):
    keyframe: KeyframeOut
    job_id: uuid.UUID


# --- helpers ---------------------------------------------------------------------------------------

def take_out(t: Take, chosen_id: uuid.UUID | None = None, guest: bool = False) -> VideoTakeOut:
    """A guest (client) sees the clip, its place in the shot and its state; the model, seed, ops, quote,
    run, error and needs-a-look reasons are the team's working material (as for keyframes)."""
    def f(v):
        return None if v is None else float(v)
    label = video.take_label(t)
    out = VideoTakeOut(id=t.id, shot_id=t.shot_id, pair_id=t.pair_id, n=t.n, slot=t.slot, label=label, tier=t.tier,
                   relation=t.relation, parent_take_id=t.parent_take_id, keyframe_id=t.keyframe_id, state=t.state,
                   error=t.error, media_id=t.media_id, duration_s=f(t.duration_s), fps=f(t.fps), width=t.width,
                   height=t.height, model_id=t.model_id, provider_id=t.provider_id, seed=t.seed, ops=t.ops or {},
                   warnings=t.warnings or [], chosen=chosen_id is not None and chosen_id == t.id,
                   needs_look=t.needs_look, needs_look_reasons=t.needs_look_reasons or [], quote_id=t.quote_id,
                   run_id=t.run_id, created_at=t.created_at)
    if guest:
        out = out.model_copy(update={"error": None, "model_id": "", "provider_id": "", "seed": None, "ops": {},
                                     "warnings": [], "needs_look": False, "needs_look_reasons": [],
                                     "quote_id": None, "run_id": None})
    return out


def pair_out(db, p: TakePair, chosen_id: uuid.UUID | None = None, guest: bool = False) -> PairOut:
    takes = list(db.scalars(select(Take).where(Take.pair_id == p.id).order_by(Take.slot.nulls_last(),
                                                                                Take.created_at)))
    slots = {t.id: t.slot for t in takes}
    rows = selects.stored(db, p.id)
    return PairOut(id=p.id, shot_id=p.shot_id, keyframe_id=p.keyframe_id, pair_type=p.pair_type, tier=p.tier,
                   state=p.state, quote_id=None if guest else p.quote_id, takes=[take_out(t, chosen_id, guest) for t in takes],
                   selects=[SelectOut(idx=r.idx, take_id=r.take_id, slot=slots.get(r.take_id), in_s=float(r.in_s),
                                      out_s=float(r.out_s)) for r in rows],
                   selects_total_s=selects.total_s(rows), created_at=p.created_at)


def _shot(db, auth: Auth, shot_id: uuid.UUID):
    from studio.preproduction.shots import load_shot
    return load_shot(db, auth, shot_id)


def _take(db, auth: Auth, take_id: uuid.UUID):
    t = db.get(Take, take_id)
    if t is None:
        raise not_found("No such take.")
    project = load_project(db, auth, t.project_id)
    shot = _shot(db, auth, t.shot_id)  # a client sees takes only of shots shared with them
    return t, shot, project


def _pair(db, auth: Auth, pair_id: uuid.UUID):
    p = db.get(TakePair, pair_id)
    if p is None:
        raise not_found("No such pair.")
    project = load_project(db, auth, p.project_id)
    shot = _shot(db, auth, p.shot_id)
    return p, shot, project


def _keyframe(db, auth: Auth, keyframe_id: uuid.UUID):
    k = db.get(Keyframe, keyframe_id)
    if k is None:
        raise not_found("No such keyframe.")
    project = load_project(db, auth, k.project_id)
    if k.shot_id is None:
        raise ApiError(409, "not_a_shot_keyframe", "Only a shot's keyframe can be animated.")
    shot = _shot(db, auth, k.shot_id)
    return k, shot, project


def _quote_pair(db, auth: Auth, project, shot, k: Keyframe | None, body: PairQuoteIn) -> PairQuoted:
    q, pair = video.quote_pair(db, auth, project, shot, k, tier=body.tier, model_id=body.model_id, seed=body.seed,
                               typed_prompt=body.prompt, chip_keys=body.chips, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to animate {shot.code} as a {body.tier} pair (takes A and B)",
                    {"shot_id": str(shot.id), "pair_id": str(pair.id), "keyframe_id": str(pair.keyframe_id),
                     "total_usd": str(q.total_usd)})
    return PairQuoted(quote=quote_out(db, auth, q), pair=pair_out(db, pair, shot.chosen_take_id),
                      started=q.state == "accepted")


# --- pairs -----------------------------------------------------------------------------------------

@router.post("/shots/{shot_id}/pairs/quote", openapi_extra={"x-agent-tool": {"name": "animate_shot", "kind": "write", "quote": True, "summary": "Animate shot {shot_id} (a pair of takes)"}}, status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_pair(shot_id: uuid.UUID, body: PairQuoteIn, auth: ItemRun, db: DBDep) -> PairQuoted:
    shot = _shot(db, auth, shot_id)
    project = load_project(db, auth, shot.project_id)
    k = None
    if body.keyframe_id is not None:
        k = db.get(Keyframe, body.keyframe_id)
        if k is None or k.project_id != shot.project_id:
            raise not_found("No such keyframe.")
    return _quote_pair(db, auth, project, shot, k, body)


@router.post("/keyframes/{keyframe_id}/pairs/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_pair_from_keyframe(keyframe_id: uuid.UUID, auth: ItemRun, db: DBDep,
                             body: PairQuoteIn | None = None) -> PairQuoted:
    k, shot, project = _keyframe(db, auth, keyframe_id)
    return _quote_pair(db, auth, project, shot, k, body or PairQuoteIn())


@router.get("/shots/{shot_id}/animate")
def animate_state(shot_id: uuid.UUID, auth: ItemView, db: DBDep, keyframe_id: uuid.UUID | None = None) -> AnimateOut:
    """Whether Animate would be allowed for the keyframe (the chosen one when left out), with every reason
    it is not, so the button can say why it is disabled."""
    shot = _shot(db, auth, shot_id)
    project = load_project(db, auth, shot.project_id)
    kid = keyframe_id or shot.chosen_keyframe_id
    k = db.get(Keyframe, kid) if kid else None
    if k is None or k.project_id != shot.project_id:
        err = policy.no_keyframe_chosen(shot)
        return AnimateOut(allowed=False, keyframe_id=None,
                          refusals=[{"check": "chosen_keyframe", "error": err.error, "detail": err.detail}])
    found = policy.refusals(db, auth, project, shot, k)
    return AnimateOut(allowed=not found, keyframe_id=k.id, refusals=found)


@router.get("/shots/{shot_id}/takes", openapi_extra={"x-agent-tool": {"name": "list_takes", "kind": "read", "summary": "List the takes of shot {shot_id}"}})
def list_takes(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> ShotTakesOut:
    shot = _shot(db, auth, shot_id)
    takes = video.for_shot(db, shot.id)
    guest = is_guest(db, auth, shot.project_id)
    pairs = db.scalars(select(TakePair).where(TakePair.shot_id == shot.id).order_by(TakePair.created_at))
    extras = video.shot_extras(db, shot.id)
    return ShotTakesOut(shot_id=shot.id, pair_type=shot.pair_type, chosen_take_id=shot.chosen_take_id,
                        take_count=len(takes), saved_by=extras["saved_by"], reroll_count=extras["reroll_count"],
                        takes=[take_out(t, shot.chosen_take_id, guest) for t in takes],
                        pairs=[pair_out(db, p, shot.chosen_take_id, guest) for p in pairs])


@router.get("/projects/{project_id}/takes/summary")
def takes_summary(project_id: uuid.UUID, auth: View, db: DBDep) -> dict[str, dict[str, Any]]:
    project = load_project(db, auth, project_id)
    out = video.summary(db, project.id)
    seen = shares.visible(db, auth, project.id, SHOT, [uuid.UUID(k) for k in out])
    return {k: v for k, v in out.items() if uuid.UUID(k) in seen}


@router.get("/takes/{take_id}", openapi_extra={"x-agent-tool": {"name": "get_take", "kind": "read", "summary": "Open take {take_id}"}})
def get_take(take_id: uuid.UUID, auth: ItemView, db: DBDep) -> TakeLineageOut:
    t, shot, _project = _take(db, auth, take_id)
    video.sync_states(db, [t])
    k = db.get(Keyframe, t.keyframe_id) if t.keyframe_id else None
    chosen = shot.chosen_take_id
    guest = is_guest(db, auth, shot.project_id)
    earlier, later = video.earlier(db, t), video.later(db, t)
    if guest:  # lineage (prompts, chips, references, settings, licence) stays with the team
        seen = shares.visible(db, auth, shot.project_id, SHOT, list({x.shot_id for x in earlier + later}))
        return TakeLineageOut(**take_out(t, chosen, True).model_dump(), motion_prompt_typed="", motion_prompt_sent="",
                              prompt_parts=[], chips=[], references=[], settings={}, licence_ack=None,
                              prompt_version_id=None, keyframe=k_out(k, shot.chosen_keyframe_id, True) if k else None,
                              earlier=[take_out(x, chosen, True) for x in earlier if x.shot_id in seen],
                              later=[take_out(x, chosen, True) for x in later if x.shot_id in seen])
    return TakeLineageOut(**take_out(t, chosen).model_dump(), motion_prompt_typed=t.motion_prompt_typed,
                      motion_prompt_sent=t.motion_prompt_sent, prompt_parts=t.prompt_parts or [],
                      chips=t.chips or [], references=t.references or [], settings=t.settings or {},
                      licence_ack=t.licence_ack, prompt_version_id=t.prompt_version_id,
                      keyframe=k_out(k, shot.chosen_keyframe_id) if k else None,
                      earlier=[take_out(x, chosen) for x in earlier],
                      later=[take_out(x, chosen) for x in later], trace_id=_trace_id(db, t.run_id),
                      **_prompt_of(db, t.prompt_version_id))


def _prompt_of(db, version_id):
    from studio.learning.links import prompt_of
    return prompt_of(db, version_id)


def _trace_id(db, run_id):
    from studio.learning.links import run_trace_id
    return run_trace_id(db, run_id)


@router.get("/pairs/{pair_id}")
def get_pair(pair_id: uuid.UUID, auth: ItemView, db: DBDep) -> PairOut:
    p, shot, _ = _pair(db, auth, pair_id)
    video.for_shot(db, shot.id)  # bring take states up to date
    return pair_out(db, p, shot.chosen_take_id, is_guest(db, auth, shot.project_id))


# --- selects ---------------------------------------------------------------------------------------

@router.put("/pairs/{pair_id}/selects")
@activity.logged
def put_selects(pair_id: uuid.UUID, body: SelectsIn, auth: ItemEdit, db: DBDep) -> PairOut:
    p, shot, project = _pair(db, auth, pair_id)
    video.for_shot(db, shot.id)
    rows = selects.set_selects(db, p, [selects.Range(r.take_id, r.in_s, r.out_s) for r in body.ranges])
    activity.record(db, auth, project.id, "edited", perms.TAKE, rows[0].take_id,
                    f"{auth.user.name} set {len(rows)} select{'s' if len(rows) != 1 else ''} of {shot.code} "
                    f"({selects.total_s(rows):g} s)", {"pair_id": str(p.id), "total_s": selects.total_s(rows)})
    return pair_out(db, p, shot.chosen_take_id)


@router.post("/pairs/{pair_id}/selects/render", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def render_selects(pair_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> Started:
    p, shot, project = _pair(db, auth, pair_id)
    new, job = selects.start_render(db, p, auth.user.id)
    activity.record(db, auth, project.id, "rendered", perms.TAKE, new.id,
                    f"{auth.user.name} cut the selects of {shot.code} into take {new.n}",
                    {"pair_id": str(p.id), "total_s": (new.ops or {}).get("total_s")})
    return Started(take=take_out(new, shot.chosen_take_id), job_id=job.id)


# --- choose ----------------------------------------------------------------------------------------

@router.post("/shots/{shot_id}/takes/{take_id}/choose")
@activity.logged
def choose_take(shot_id: uuid.UUID, take_id: uuid.UUID, auth: ItemChoose, db: DBDep) -> ChooseOut:
    shot = _shot(db, auth, shot_id)
    t = db.get(Take, take_id)
    if t is None or t.shot_id != shot.id:
        raise not_found("No such take.")
    info = video.choose(db, shot, t)
    activity.record(db, auth, shot.project_id, "chose", perms.TAKE, t.id,
                    f"{auth.user.name} chose take {t.n}{t.slot or ''} for {shot.code}",
                    {"shot_id": str(shot.id), **info})
    return ChooseOut(take=take_out(t, shot.chosen_take_id), **info)


# --- frames ----------------------------------------------------------------------------------------

@router.post("/takes/{take_id}/last-frame", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def last_frame(take_id: uuid.UUID, auth: ItemEdit, db: DBDep, body: LastFrameIn | None = None) -> FrameStarted:
    t, shot, project = _take(db, auth, take_id)
    if shot.chosen_take_id != t.id:
        raise ApiError(409, "not_chosen_take", f"Take {t.n}{t.slot or ''} is not {shot.code}'s chosen take: the "
                                               f"next shot starts from the chosen take's last frame.")
    target_id = body.shot_id if body and body.shot_id else None
    target = _shot(db, auth, target_id) if target_id else video.neighbour_shot(db, shot, 1)
    if target is None or target.project_id != shot.project_id:
        raise ApiError(409, "no_next_shot", f"{shot.code} has no shot after it to continue into.")
    k, job = video.start_frame(db, t, target, t=None, by=auth.user.id)
    activity.record(db, auth, project.id, "made", gen_perms.KEYFRAME, k.id,
                    f"{auth.user.name} took the last frame of {shot.code} take {t.n}{t.slot or ''} as keyframe "
                    f"{k.n} of {target.code}", {"source_take_id": str(t.id), "shot_id": str(target.id)})
    return FrameStarted(keyframe=k_out(k, target.chosen_keyframe_id), job_id=job.id)


@router.post("/takes/{take_id}/frame", status_code=status.HTTP_202_ACCEPTED)
@activity.logged
def frame(take_id: uuid.UUID, body: FrameIn, auth: ItemEdit, db: DBDep) -> FrameStarted:
    t, shot, project = _take(db, auth, take_id)
    k, job = video.start_frame(db, t, shot, t=body.t, by=auth.user.id)
    activity.record(db, auth, project.id, "made", gen_perms.KEYFRAME, k.id,
                    f"{auth.user.name} took the frame at {body.t:g} s of take {t.n}{t.slot or ''} as keyframe "
                    f"{k.n} of {shot.code}", {"source_take_id": str(t.id), "t": body.t})
    return FrameStarted(keyframe=k_out(k, shot.chosen_keyframe_id), job_id=job.id)
