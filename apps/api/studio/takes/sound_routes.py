# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sound routes: voices, voice lines, music cues and audio clips (takes-and-edits design, "Endpoints").

GET, POST /projects/{id}/voices                  projects.view / audio.edit
POST /voices/{id}/design/quote                   generation.run   candidate takes from the description
POST /voices/{id}/keep                           audio.edit       one candidate becomes the reference
GET, POST /projects/{id}/voice-lines             projects.view / audio.edit
POST /projects/{id}/voice-lines/seed             audio.edit       one line per spoken beat of the breakdown
PATCH /voice-lines/{id}                          audio.edit       text, direction, speaker
POST /voice-lines/{id}/generate/quote            generation.run   cloned from the speaker's kept voice
GET /projects/{id}/music-cues                    projects.view    from the approved music card's cue sheet
POST /projects/{id}/music-cues/{key}/generate/quote  generation.run
GET /projects/{id}/audio-clips                   projects.view
POST /audio-clips/{id}/choose                    audio.edit

A client (guest) sees only voices and clips shared with them, and no lines or cues.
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
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.people import shares
from studio.projects import activity
from studio.takes import perms, sound
from studio.takes.models import AudioClip, Voice, VoiceLine

router = APIRouter(tags=["sound"])

View = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
Edit = Annotated[Auth, Depends(require(perms.AUDIO_EDIT))]
Run = Annotated[Auth, Depends(require(perms.GENERATION_RUN))]
ItemEdit = Annotated[Auth, Depends(require(perms.AUDIO_EDIT, project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]


class VoiceIn(BaseModel):
    character_asset_id: uuid.UUID
    description: str = Field(min_length=1, max_length=2000)


class DesignIn(BaseModel):
    count: int = Field(sound.DEFAULT_CANDIDATES, ge=1, le=6)
    model_id: str | None = None
    via: str = "app"


class KeepIn(BaseModel):
    media_id: uuid.UUID


class VoiceOut(BaseModel):
    id: uuid.UUID
    character_asset_id: uuid.UUID
    n: int
    description: str
    model_id: str | None
    reference_media_id: uuid.UUID | None
    candidates: list[dict[str, Any]]
    state: str
    job_state: str | None
    error: str | None
    created_at: dt.datetime


class LineIn(BaseModel):
    text: str = Field("", max_length=4000)
    direction: str = Field("", max_length=1000)
    character_asset_id: uuid.UUID | None = None
    scene_key: str | None = None
    beat_key: str | None = None


class LinePatch(BaseModel):
    text: str | None = Field(None, max_length=4000)
    direction: str | None = Field(None, max_length=1000)
    character_asset_id: uuid.UUID | None = None


class LineOut(BaseModel):
    id: uuid.UUID
    character_asset_id: uuid.UUID | None
    beat_element_id: uuid.UUID | None
    scene_key: str | None
    beat_key: str | None
    text: str
    direction: str
    position: int


class SoundGenerateIn(BaseModel):
    model_id: str | None = None
    via: str = "app"


class CueOut(BaseModel):
    key: str
    cue: str
    scenes: str
    scene_keys: list[str]
    beat_keys: list[str]
    seconds: float
    bpm: float | None
    bpm_from: str | None
    prompt: str
    feel: Any = None
    first_shot_id: str | None


class ClipOut(BaseModel):
    id: uuid.UUID
    kind: str
    voice_id: uuid.UUID | None
    line_id: uuid.UUID | None
    cue_key: str | None
    media_id: uuid.UUID | None
    duration_s: float | None
    placement: dict[str, Any]
    prompt_sent: str
    model_id: str
    provider_id: str
    seed: int | None
    settings: dict[str, Any]
    quote_id: uuid.UUID | None
    run_id: uuid.UUID | None
    chosen: bool
    state: str
    error: str | None
    created_at: dt.datetime


class SoundQuoteStarted(BaseModel):
    quote: QuoteOut
    started: bool


def voice_out(db, v: Voice, guest: bool = False) -> VoiceOut:
    """A guest (client) hears a shared voice's candidates and the kept one; the description sent to the
    model, the model, each candidate's run and seed, and the job's state and error stay with the team."""
    if guest:
        return VoiceOut(id=v.id, character_asset_id=v.character_asset_id, n=v.n, description="", model_id=None,
                        reference_media_id=v.reference_media_id,
                        candidates=[{"media_id": c.get("media_id"), "n": c.get("n")} for c in v.candidates or []],
                        state=v.state, job_state=None, error=None, created_at=v.created_at)
    st = sound.design_status(db, v)
    return VoiceOut(id=v.id, character_asset_id=v.character_asset_id, n=v.n, description=v.description,
                    model_id=v.model_id, reference_media_id=v.reference_media_id, candidates=v.candidates or [],
                    state=v.state, job_state=st["job_state"], error=st["error"], created_at=v.created_at)


def line_out(x: VoiceLine) -> LineOut:
    return LineOut(id=x.id, character_asset_id=x.character_asset_id, beat_element_id=x.beat_element_id,
                   scene_key=x.scene_key, beat_key=x.beat_key, text=x.text, direction=x.direction, position=x.position)


def clip_out(c: AudioClip, guest: bool = False) -> ClipOut:
    """A guest (client) hears a shared clip and sees where it sits; the prompt, model, provider, seed,
    settings, quote, run and error stay with the team (as for takes and blocking runs)."""
    if guest:
        return ClipOut(id=c.id, kind=c.kind, voice_id=c.voice_id, line_id=c.line_id, cue_key=c.cue_key,
                       media_id=c.media_id, duration_s=None if c.duration_s is None else float(c.duration_s),
                       placement=c.placement or {}, prompt_sent="", model_id="", provider_id="", seed=None,
                       settings={}, quote_id=None, run_id=None, chosen=c.chosen, state=c.state, error=None,
                       created_at=c.created_at)
    return ClipOut(id=c.id, kind=c.kind, voice_id=c.voice_id, line_id=c.line_id, cue_key=c.cue_key,
                   media_id=c.media_id, duration_s=None if c.duration_s is None else float(c.duration_s),
                   placement=c.placement or {}, prompt_sent=c.prompt_sent, model_id=c.model_id,
                   provider_id=c.provider_id, seed=c.seed, settings=c.settings or {}, quote_id=c.quote_id,
                   run_id=c.run_id, chosen=c.chosen, state=c.state, error=c.error, created_at=c.created_at)


def _guest(db, auth: Auth, project_id: uuid.UUID) -> bool:
    return shares.is_guest(shares._effective_role(db, auth, project_id))


def _voice(db, auth: Auth, voice_id: uuid.UUID):
    v = db.get(Voice, voice_id)
    if v is None:
        raise not_found("No such voice.")
    project = load_project(db, auth, v.project_id)
    if not shares.can_see(db, auth, project.id, perms.VOICE, v.id):
        raise not_found("No such voice.")
    return v, project


def _line(db, auth: Auth, line_id: uuid.UUID):
    x = db.get(VoiceLine, line_id)
    if x is None:
        raise not_found("No such line.")
    project = load_project(db, auth, x.project_id)
    if _guest(db, auth, project.id):
        raise not_found("No such line.")
    return x, project


def _name(db, project_id, asset_id) -> str:
    return sound.character(db, project_id, asset_id).name if asset_id else "nobody yet"


# --- voices ----------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/voices")
def list_voices(project_id: uuid.UUID, auth: View, db: DBDep,
                character_asset_id: uuid.UUID | None = None) -> list[VoiceOut]:
    project = load_project(db, auth, project_id)
    q = select(Voice).where(Voice.project_id == project.id)
    if character_asset_id:
        q = q.where(Voice.character_asset_id == character_asset_id)
    rows = list(db.scalars(q.order_by(Voice.character_asset_id, Voice.n)))
    seen = shares.visible(db, auth, project.id, perms.VOICE, [v.id for v in rows])
    guest = _guest(db, auth, project.id)
    return [voice_out(db, v, guest) for v in rows if v.id in seen]


@router.post("/projects/{project_id}/voices", status_code=status.HTTP_201_CREATED)
@activity.logged
def create_voice(project_id: uuid.UUID, body: VoiceIn, auth: Edit, db: DBDep) -> VoiceOut:
    project = load_project(db, auth, project_id)
    v = sound.create_voice(db, auth, project, body.character_asset_id, body.description)
    activity.record(db, auth, project.id, "created", perms.VOICE, v.id,
                    f"{auth.user.name} described {_name(db, project.id, v.character_asset_id)}'s voice "
                    f"(version {v.n})", {"character_asset_id": str(v.character_asset_id), "n": v.n})
    return voice_out(db, v)


@router.post("/voices/{voice_id}/design/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_design(voice_id: uuid.UUID, auth: ItemRun, db: DBDep, body: DesignIn | None = None) -> SoundQuoteStarted:
    v, project = _voice(db, auth, voice_id)
    body = body or DesignIn()
    q = sound.quote_design(db, auth, project, v, count=body.count, model_id=body.model_id,
                           via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked for {body.count} takes of "
                    f"{_name(db, project.id, v.character_asset_id)}'s voice (version {v.n})",
                    {"voice_id": str(v.id), "total_usd": str(q.total_usd)})
    return SoundQuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")


@router.post("/voices/{voice_id}/keep")
@activity.logged
def keep_voice(voice_id: uuid.UUID, body: KeepIn, auth: ItemEdit, db: DBDep) -> VoiceOut:
    v, project = _voice(db, auth, voice_id)
    sound.keep(db, v, body.media_id)
    activity.record(db, auth, project.id, "kept", perms.VOICE, v.id,
                    f"{auth.user.name} kept a take as {_name(db, project.id, v.character_asset_id)}'s voice "
                    f"(version {v.n})", {"media_id": str(body.media_id), "n": v.n})
    return voice_out(db, v)


# --- lines -----------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/voice-lines")
def list_lines(project_id: uuid.UUID, auth: View, db: DBDep) -> list[LineOut]:
    project = load_project(db, auth, project_id)
    if _guest(db, auth, project.id):
        return []
    rows = db.scalars(select(VoiceLine).where(VoiceLine.project_id == project.id)
                      .order_by(VoiceLine.position, VoiceLine.created_at))
    return [line_out(x) for x in rows]


@router.post("/projects/{project_id}/voice-lines", status_code=status.HTTP_201_CREATED)
@activity.logged
def create_line(project_id: uuid.UUID, body: LineIn, auth: Edit, db: DBDep) -> LineOut:
    from sqlalchemy import func
    project = load_project(db, auth, project_id)
    if body.character_asset_id:
        sound.character(db, project.id, body.character_asset_id)
    pos = int(db.scalar(select(func.coalesce(func.max(VoiceLine.position), 0)).where(
        VoiceLine.project_id == project.id)) or 0) + 1
    x = VoiceLine(company_id=auth.company_id, project_id=project.id, character_asset_id=body.character_asset_id,
                  scene_key=body.scene_key, beat_key=body.beat_key, text=body.text, direction=body.direction,
                  position=pos, created_by=auth.user_id)
    db.add(x)
    db.flush()
    activity.record(db, auth, project.id, "created", perms.VOICE, None,
                    f"{auth.user.name} added a line for {_name(db, project.id, x.character_asset_id)}",
                    {"line_id": str(x.id)})
    return line_out(x)


@router.post("/projects/{project_id}/voice-lines/seed", status_code=status.HTTP_201_CREATED)
@activity.logged
def seed_lines(project_id: uuid.UUID, auth: Edit, db: DBDep) -> list[LineOut]:
    project = load_project(db, auth, project_id)
    made = sound.seed_lines(db, auth, project)
    activity.record(db, auth, project.id, "created", perms.VOICE, None,
                    f"{auth.user.name} proposed {len(made)} line{'s' if len(made) != 1 else ''} from the breakdown",
                    {"line_ids": [str(x.id) for x in made]})
    return [line_out(x) for x in made]


@router.patch("/voice-lines/{line_id}")
@activity.logged
def patch_line(line_id: uuid.UUID, body: LinePatch, auth: ItemEdit, db: DBDep) -> LineOut:
    x, project = _line(db, auth, line_id)
    fields = body.model_dump(exclude_unset=True)
    if fields.get("character_asset_id"):
        sound.character(db, project.id, fields["character_asset_id"])
    for k, v in fields.items():
        if k in ("text", "direction") and v is None:
            v = ""
        setattr(x, k, v)
    x.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    activity.record(db, auth, project.id, "edited", perms.VOICE, None,
                    f"{auth.user.name} edited a line of {_name(db, project.id, x.character_asset_id)}",
                    {"line_id": str(x.id), "fields": sorted(fields)})
    return line_out(x)


@router.post("/voice-lines/{line_id}/generate/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_line(line_id: uuid.UUID, auth: ItemRun, db: DBDep, body: SoundGenerateIn | None = None) -> SoundQuoteStarted:
    x, project = _line(db, auth, line_id)
    body = body or SoundGenerateIn()
    q = sound.quote_line(db, auth, project, x, model_id=body.model_id, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to voice a line of {_name(db, project.id, x.character_asset_id)}",
                    {"line_id": str(x.id), "total_usd": str(q.total_usd)})
    return SoundQuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")


# --- music cues ------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/music-cues")
def list_cues(project_id: uuid.UUID, auth: View, db: DBDep) -> list[CueOut]:
    project = load_project(db, auth, project_id)
    if _guest(db, auth, project.id):
        return []
    return [CueOut(**c) for c in sound.cues(db, project.id)]


@router.post("/projects/{project_id}/music-cues/{key}/generate/quote", status_code=status.HTTP_201_CREATED)
@activity.logged
def quote_cue(project_id: uuid.UUID, key: str, auth: Run, db: DBDep, body: SoundGenerateIn | None = None) -> SoundQuoteStarted:
    project = load_project(db, auth, project_id)
    body = body or SoundGenerateIn()
    q = sound.quote_cue(db, auth, project, key, model_id=body.model_id, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", gen_perms.QUOTE, q.id,
                    f"{auth.user.name} asked to score cue {key}", {"cue_key": key, "total_usd": str(q.total_usd)})
    return SoundQuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")


# --- clips -----------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/audio-clips")
def list_clips(project_id: uuid.UUID, auth: View, db: DBDep, kind: Literal["voice", "music"] | None = None,
               line_id: uuid.UUID | None = None, cue_key: str | None = None) -> list[ClipOut]:
    project = load_project(db, auth, project_id)
    q = select(AudioClip).where(AudioClip.project_id == project.id)
    if kind:
        q = q.where(AudioClip.kind == kind)
    if line_id:
        q = q.where(AudioClip.line_id == line_id)
    if cue_key:
        q = q.where(AudioClip.cue_key == cue_key)
    rows = list(db.scalars(q.order_by(AudioClip.created_at)))
    sound.sync_clips(db, rows)
    seen = shares.visible(db, auth, project.id, perms.AUDIO_CLIP, [c.id for c in rows])
    guest = _guest(db, auth, project.id)
    return [clip_out(c, guest) for c in rows if c.id in seen]


@router.post("/audio-clips/{clip_id}/choose")
@activity.logged
def choose_clip(clip_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> ClipOut:
    c = db.get(AudioClip, clip_id)
    if c is None:
        raise not_found("No such clip.")
    project = load_project(db, auth, c.project_id)
    sound.choose(db, c)
    what = f"cue {c.cue_key}" if c.kind == "music" else "a line"
    activity.record(db, auth, project.id, "chose", perms.AUDIO_CLIP, c.id,
                    f"{auth.user.name} chose a {c.kind} clip for {what}", {"line_id": str(c.line_id or ""),
                                                                           "cue_key": c.cue_key})
    return clip_out(c)
