# SPDX-License-Identifier: AGPL-3.0-or-later
"""Upscale chosen clips through generation-core quotes (upscale spec; design, "Upscale").

POST /timelines/{id}/upscale/quote   timeline.edit + generation.run   per-clip runs priced in one quote
POST /timelines/{id}/upscale         timeline.edit (+ the quote's run or spend right)   yes or no
GET  /timelines/{id}/upscales        projects.view                    each clip's upscales and their state
POST /upscales/{id}/use              timeline.edit                    switch the clip to upscaled or original

Flow. Quoting writes one `clip_upscales` row per clip and queues `edit.upscale_input` (render pool), which
renders the clip's source range with its grade baked in to a file whose asset id was chosen up front, so the
quote can reference it. Nothing paid runs then: the quote is made with `auto_run=False`, so even a free
quote waits for a yes. Accepting (`quotes.accept`: expiry, re-price, licence acknowledgements, budget) needs
every input ready (409 `input_not_ready` otherwise) and queues one `gen.run` per clip. When a run stores its
output, the `clip_upscale` target hook writes a new take version (relation `upscale`, parent the original,
model, provider, factor, the baked grade and the range in `ops`), leaving the original take as it was. A
provider failure is the run's and the job's error, shown on the upscale; the timeline is never changed by
an upscale. Choosing the upscaled take is a timeline edit (`/use`): the clip's source becomes the new take
from frame 0 of it, its grade is cleared (it is baked in), and the original stays among its alternates;
choosing the original again restores the range and grade.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import pathlib
import tempfile
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset, Job
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.edit import doc, editops, ffmpeg, perms, timelines
from studio.edit.models import ClipUpscale
from studio.edit.routes import TimelineOut, load_timeline, timeline_out
from studio.generation.quote_routes import QuoteOut, quote_out, refusal_response
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.takes import ops

router = APIRouter(tags=["timeline"])
ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require(perms.TIMELINE_EDIT, project_param=None, project_from_item=True))]

PURPOSE = "clip_upscale"
INPUT_KIND = "edit.upscale_input"
OPERATION = "video.upscale"
MAX_CLIPS = 20


# --- quote ------------------------------------------------------------------------------------------------

class UpscaleQuoteIn(BaseModel):
    clips: list[str] = Field(min_length=1, max_length=MAX_CLIPS)
    factor: int = Field(2, ge=2, le=4)
    model_id: str = Field(min_length=1, max_length=120, description="A model with the `video.upscale` operation.")
    base_version: int | None = Field(None, ge=0)


class UpscaleOut(BaseModel):
    id: uuid.UUID
    clip_id: str
    take_id: uuid.UUID
    take_version: int
    model_id: str
    provider_id: str
    factor: int
    state: str
    input_ready: bool
    quote_id: uuid.UUID | None
    job_id: uuid.UUID | None
    error: str | None
    result_take_id: uuid.UUID | None
    created_at: dt.datetime


class UpscaleQuoteOut(BaseModel):
    quote: QuoteOut
    upscales: list[UpscaleOut]


def _role(db: DB, auth: Auth, project_id: uuid.UUID) -> str | None:
    from studio.people import shares
    return shares._effective_role(db, auth, project_id)


def _need(db: DB, auth: Auth, project_id: uuid.UUID, permission: str) -> None:
    from studio.people.permissions import allows
    if not allows(_role(db, auth, project_id), permission):
        raise ApiError(403, "forbidden", "You do not have permission to do that.", permission=permission)


def _job_state(db: DB, job_id: uuid.UUID | None) -> tuple[str | None, str | None]:
    if job_id is None:
        return None, None
    j = db.get(Job, job_id)
    return (j.state, j.error) if j else (None, None)


def upscale_out(db: DB, u: ClipUpscale) -> UpscaleOut:
    st, err = u.state, u.error
    if st == "running":  # the provider's failure is the gen job's: show it as the upscale's
        js, jerr = _job_state(db, u.job_id)
        if js in ("failed", "cancelled"):
            st, err = ("failed" if js == "failed" else "cancelled"), jerr
    input_id = (u.quote or {}).get("input_asset_id")
    ready = bool(input_id) and db.get(Asset, uuid.UUID(input_id)) is not None
    return UpscaleOut(id=u.id, clip_id=u.timeline_clip_id, take_id=u.take_id, take_version=u.take_version,
                      model_id=u.model, provider_id=u.provider, factor=u.factor, state=st, input_ready=ready,
                      quote_id=u.quote_id, job_id=u.job_id, error=err, result_take_id=u.result_take_id,
                      created_at=u.created_at)


@router.post("/timelines/{timeline_id}/upscale/quote", status_code=status.HTTP_201_CREATED)
def quote_upscale(timeline_id: uuid.UUID, body: UpscaleQuoteIn, auth: ItemEdit, db: DBDep) -> UpscaleQuoteOut:
    from studio.generation import quotes
    from studio.generation.providers import registry
    from studio.generation.providers.contract import GenRequest, Reference
    from studio.takes.models import Take
    t, project = load_timeline(db, auth, timeline_id)
    _need(db, auth, project.id, perms.GENERATION_RUN)
    found = registry.find_model(body.model_id)
    if found is None or OPERATION not in (found[1].operations or []):
        raise ApiError(422, "not_an_upscaler", f"{body.model_id} cannot upscale video.")
    n, tl = timelines.current_doc(db, t, project)
    if body.base_version is not None and body.base_version != n:
        raise ApiError(409, "stale_version", f"The timeline is at version {n}.", latest=n)
    runs, rows = [], []
    for cid in dict.fromkeys(body.clips):
        found_clip = tl.find(cid)
        if found_clip is None:
            raise ApiError(422, "unknown_clip", f"There is no clip {cid}.", clip=cid)
        track, c = found_clip
        if track.kind != "video" or c.source.type != "take":
            raise ApiError(422, "not_a_take", f"Clip {cid} is not a video take.", clip=cid)
        take = db.get(Take, c.source.take_id)
        if take is None or take.media_id is None or take.state != "ready":
            raise ApiError(422, "source_not_ready", f"Clip {cid}'s take is not finished.", clip=cid)
        input_id = uuid.uuid4()
        seconds = round(c.length * tl.fps[1] / tl.fps[0], 4)
        u = ClipUpscale(company_id=project.company_id, project_id=project.id, timeline_id=t.id,
                        timeline_clip_id=cid, take_id=take.id, take_version=take.n,
                        provider=body.model_id.split(":", 1)[0],
                        model=body.model_id, factor=body.factor, state="quoted",
                        quote={"input_asset_id": str(input_id), "src_in": c.src_in, "src_out": c.src_out,
                               "fps": list(tl.fps), "grade": c.grade.model_dump(mode="json") if c.grade else None,
                               "timeline_version": n})
        db.add(u)
        db.flush()
        rows.append(u)
        w, h = take.width or tl.width, take.height or tl.height
        req = GenRequest(model_id=body.model_id, operation=OPERATION, seconds=seconds,
                         fps=round(tl.fps[0] / tl.fps[1]), width=w * body.factor, height=h * body.factor,
                         references=[Reference(name=f"{cid}.mp4", role="source", media_id=str(input_id))],
                         params={"factor": body.factor})
        runs.append(quotes.RunSpec(req, {"kind": PURPOSE, "upscale_id": str(u.id)}, label=f"upscale {cid}"))
    try:
        q = quotes.create(db, auth, project.id, purpose=PURPOSE, runs=runs, auto_run=False,
                          context={"timeline_id": str(t.id), "version": n, "clips": list(dict.fromkeys(body.clips))})
    except quotes.QuoteError as e:
        raise ApiError(422, e.error, e.detail) from None
    for u in rows:
        u.quote_id = q.id
        queue.enqueue(db, project.company_id, INPUT_KIND, {"upscale_id": str(u.id)}, project_id=project.id,
                      created_by=auth.user_id, max_attempts=2)
    db.flush()
    return UpscaleQuoteOut(quote=quote_out(db, auth, q), upscales=[upscale_out(db, u) for u in rows])


# --- yes or no --------------------------------------------------------------------------------------------

class UpscaleAcceptIn(BaseModel):
    quote_id: uuid.UUID
    accept: bool
    acknowledged: list[str] = []


@router.post("/timelines/{timeline_id}/upscale", responses={409: {"description": "Refused; see `error`."}})
def accept_upscale(timeline_id: uuid.UUID, body: UpscaleAcceptIn, auth: ItemEdit, db: DBDep) -> list[UpscaleOut]:
    from studio.generation import quotes
    from studio.generation.models import Quote
    t, project = load_timeline(db, auth, timeline_id)
    q = db.get(Quote, body.quote_id)
    if q is None or q.project_id != project.id or q.purpose != PURPOSE:
        raise not_found("No such upscale quote.")
    rows = list(db.scalars(select(ClipUpscale).where(ClipUpscale.quote_id == q.id).order_by(ClipUpscale.created_at)))
    if not body.accept:  # closing the quote: nothing runs
        for u in rows:
            if u.state == "quoted":
                u.state = "cancelled"
        if q.state == "open":
            q.state = "refused"
        db.flush()
        return [upscale_out(db, u) for u in rows]
    missing = quotes.may_accept(_role(db, auth, project.id), q)
    if missing:
        raise ApiError(403, "forbidden", "You do not have permission to run this quote.", permission=missing)
    if any(u.state != "quoted" for u in rows):
        raise ApiError(409, "not_open", "This upscale was already answered.")
    if not all(upscale_out(db, u).input_ready for u in rows):
        raise ApiError(409, "input_not_ready", "The graded clips are still being prepared; try again in a moment.")
    res = quotes.accept(db, auth, q, acknowledged=body.acknowledged, via="app")
    if isinstance(res, quotes.Refusal):  # returned, not raised: a fresh quote it left behind must commit
        if res.extra.get("new_quote_id"):
            for u in rows:  # the fresh quote carries the same runs and targets
                u.quote_id = uuid.UUID(res.extra["new_quote_id"])
            db.flush()
        return refusal_response(res)
    by_upscale = {}
    for job_id in res:
        j = db.get(Job, job_id)
        if j is not None:
            by_upscale[(j.input.get("target") or {}).get("upscale_id")] = job_id
    for u in rows:
        u.state, u.accepted_by, u.job_id = "running", auth.user_id, by_upscale.get(str(u.id))
    db.flush()
    activity.record(db, auth, project.id, "upscale_started", perms.TIMELINE, t.id,
                    f"{auth.user.name} started a {rows[0].factor}x upscale of "
                    f"{', '.join(u.timeline_clip_id for u in rows)}",
                    {"quote_id": str(q.id), "clips": [u.timeline_clip_id for u in rows]})
    return [upscale_out(db, u) for u in rows]


@router.get("/timelines/{timeline_id}/upscales")
def list_upscales(timeline_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[UpscaleOut]:
    from studio.edit import guests
    t, project = load_timeline(db, auth, timeline_id)
    if guests.is_guest(db, auth, project.id):
        return []
    rows = db.scalars(select(ClipUpscale).where(ClipUpscale.timeline_id == t.id)
                      .order_by(ClipUpscale.created_at.desc()).limit(200))
    return [upscale_out(db, u) for u in rows]


# --- choosing upscaled or original -------------------------------------------------------------------------

class UseIn(BaseModel):
    use: Literal["upscaled", "original"]
    base_version: int = Field(ge=0)


@router.post("/upscales/{upscale_id}/use", status_code=status.HTTP_201_CREATED)
def use_upscale(upscale_id: uuid.UUID, body: UseIn, auth: ItemEdit, db: DBDep) -> TimelineOut:
    from studio.edit.models import Timeline
    u = db.get(ClipUpscale, upscale_id)
    if u is None:
        raise not_found("No such upscale.")
    project = load_project(db, auth, u.project_id)
    t = db.get(Timeline, u.timeline_id)
    n, tl = timelines.current_doc(db, t, project)
    if body.base_version != n:
        raise ApiError(409, "stale_version", f"The timeline is at version {n}.", latest=n)
    if u.result_take_id is None:
        raise ApiError(409, "not_ready", "The upscale has not finished.")
    info = u.quote or {}
    cid = u.timeline_clip_id
    src_in, src_out = int(info.get("src_in") or 0), int(info.get("src_out") or 0)
    if body.use == "upscaled":  # the upscaled file is exactly the old range, grade baked in
        src = doc.parse_source({"type": "take", "take_id": str(u.result_take_id)})
        op_list = [editops.SwapSource(clip=cid, source=src), editops.Trim(clip=cid, src_in=0, src_out=src_out - src_in),
                   editops.SetGrade(clip=cid, grade=None)]
    else:
        src = doc.parse_source({"type": "take", "take_id": str(u.take_id)})
        op_list = [editops.SwapSource(clip=cid, source=src), editops.Trim(clip=cid, src_in=src_in, src_out=src_out),
                   editops.SetGrade(clip=cid, grade=info.get("grade"))]
    try:
        new = editops.apply(tl, op_list)
    except editops.OpFailed as e:
        raise ApiError(422, "bad_op", e.message, op_index=e.index, clip=u.timeline_clip_id) from None
    v = timelines.save(db, auth, t, project, n, new, via="upscale",
                       note=f"{u.timeline_clip_id}: {'upscaled' if body.use == 'upscaled' else 'original'} take")
    activity.record(db, auth, project.id, "edited", perms.TIMELINE, t.id,
                    f"{auth.user.name} chose the {body.use} take for {u.timeline_clip_id} → v{v.version}",
                    {"version": v.version, "upscale_id": str(u.id), "use": body.use})
    return timeline_out(db, project, t)


# --- jobs and hooks ---------------------------------------------------------------------------------------

@handler(INPUT_KIND, pool="render", max_attempts=2)
def prepare_input(ctx: JobContext) -> dict:
    """The clip's source range with its grade baked in, at the take's own size, stored under the asset id
    the quote already references."""
    from studio.media.store import get_store
    from studio.takes.models import Take
    with tenant_session(ctx.company_id) as db:
        u = db.get(ClipUpscale, uuid.UUID(ctx.input["upscale_id"]))
        if u is None:
            raise LookupError("the upscale is gone")
        take = db.get(Take, u.take_id)
        src_key = db.get(Asset, take.media_id).key
        info = dict(u.quote or {})
        grade = doc.Grade.model_validate(info["grade"]) if info.get("grade") else None
        lut_key = None
        if grade is not None and grade.lut_asset_id is not None:
            la = db.get(Asset, grade.lut_asset_id)
            lut_key = la.key if la is not None and la.project_id == u.project_id else None
        project_id, input_id = u.project_id, uuid.UUID(info["input_asset_id"])
        if db.get(Asset, input_id) is not None:
            return {"asset_id": str(input_id), "skipped": True}
    store = get_store()
    fps = tuple(info.get("fps") or (24, 1))
    with tempfile.TemporaryDirectory(prefix="upscale-") as tmp:
        tmpd = pathlib.Path(tmp)
        src = tmpd / "src"
        src.write_bytes(store.get(src_key))
        lut = None
        if lut_key:
            lut = tmpd / "lut.cube"
            lut.write_bytes(store.get(lut_key))
        clip = doc.Clip.model_validate({"id": "x", "source": {"type": "take", "take_id": str(uuid.uuid4())},
                                        "src_in": 0, "src_out": 1, "at": 0,
                                        "grade": grade.model_dump(mode="json") if grade else None})
        vf = [f"fps={ffmpeg.fps_arg(fps)}", f"trim=start_frame={int(info['src_in'])}:end_frame={int(info['src_out'])}",
              "setpts=PTS-STARTPTS", *ffmpeg.grade_filters(clip, lut), "format=yuv420p"]
        out = tmpd / "input.mp4"
        ops._run([ops.ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                  *ffmpeg.input_args(src), "-vf", ",".join(vf), "-an", "-c:v", "libx264", "-preset", "fast",
                  "-crf", "14", "-movflags", "+faststart", str(out)])
        data = out.read_bytes()
    key = f"{ctx.company_id}/{project_id}/{input_id}"
    store.put(key, data, "video/mp4")
    with tenant_session(ctx.company_id) as db:
        db.add(Asset(id=input_id, company_id=ctx.company_id, project_id=project_id, key=key,
                     filename="upscale-input.mp4", content_type="video/mp4", size=len(data),
                     sha256=hashlib.sha256(data).hexdigest(), created_by=ctx.job.created_by))
    return {"asset_id": str(input_id)}


def on_stored(db: DB, target: dict[str, Any], run, asset_ids: list[uuid.UUID]) -> None:
    """generation runner target hook: the upscaled file becomes a new version of the take."""
    from studio.takes import video
    from studio.takes.models import Take
    u = db.get(ClipUpscale, uuid.UUID(target["upscale_id"]))
    if u is None or not asset_ids:
        return
    orig = db.get(Take, u.take_id)
    info = u.quote or {}
    fps = tuple(info.get("fps") or (24, 1))
    frames = int(info["src_out"]) - int(info["src_in"])
    new = Take(company_id=orig.company_id, project_id=orig.project_id, shot_id=orig.shot_id, keyframe_id=orig.keyframe_id,
               n=video.next_n(db, orig.shot_id), tier=orig.tier, relation="upscale", parent_take_id=orig.id,
               media_id=asset_ids[0], duration_s=Decimal(str(round(frames * fps[1] / fps[0], 4))),
               fps=Decimal(str(round(fps[0] / fps[1], 4))),
               width=(orig.width or 0) * u.factor or None, height=(orig.height or 0) * u.factor or None,
               model_id=u.model, provider_id=getattr(run, "provider_id", None) or u.provider,
               quote_id=u.quote_id, run_id=getattr(run, "id", None), state="ready", created_by=u.accepted_by,
               settings={"factor": u.factor},
               ops={"op": "upscale", "factor": u.factor, "from_take_id": str(orig.id), "from_take_version": orig.n,
                    "src_in": info.get("src_in"), "src_out": info.get("src_out"), "grade_baked": info.get("grade"),
                    "input_asset_id": info.get("input_asset_id")})
    db.add(new)
    db.flush()
    u.state, u.result_take_id, u.error = "ready", new.id, None


def install() -> None:
    """Runs on import, so the gen worker (which imports this module through the job registry) has the hook."""
    from studio.generation import runner
    runner.TARGET_HOOKS[PURPOSE] = on_stored


install()

