# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyframe routes.

POST /shots/{id}/keyframes/quote            generation.run   drafts (Gate D); free + no warnings runs at once
POST /keyframes/{id}/final/quote            generation.run   final from the shot's chosen draft (Gate D)
POST /keyframes/{id}/reroll/quote           generation.run   same inputs, new seed
POST /locks/{id}/tests/generate/quote       generation.run   one image per lock test (no Gate D)
GET  /shots/{id}/keyframes/prompt           projects.view    preview of the prompt "Get quote" would send
GET  /shots/{id}/keyframes                  projects.view    versions with state and needs-a-look
GET  /keyframes/{id}                        projects.view    lineage, earlier and later
POST /shots/{id}/keyframes/{kid}/choose     content.edit     the shot's current keyframe (storyboard slot)
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.generation import keyframes, perms, prompt_lint
from studio.generation.models import Keyframe
from studio.generation.quote_routes import QuoteOut, quote_out, via_of
from studio.projects import activity

router = APIRouter(tags=["keyframes"])

ItemView = Annotated[Auth, Depends(require("projects.view", project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.GENERATION_RUN, project_param=None, project_from_item=True))]
ItemEdit = Annotated[Auth, Depends(require("content.edit", project_param=None, project_from_item=True))]


class DraftsIn(BaseModel):
    count: int = Field(4, ge=1, le=keyframes.MAX_DRAFTS)
    model_id: str | None = Field(None, description="Leave out to use the project's keyframe draft model.")
    prompt: str | None = Field(None, description="Typed override of the shot's keyframe prompt.")
    chips: list[str] | None = Field(None, description="Chip keys (`pack/entry`); leave out to use the shot plan's.")
    via: str = "app"


class FinalIn(BaseModel):
    model_id: str | None = None
    via: str = "app"


class LockTestsIn(BaseModel):
    project_id: uuid.UUID | None = Field(None, description="Needed when the character is company-wide.")
    model_id: str | None = None
    via: str = "app"


class KeyframeOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    shot_id: uuid.UUID | None
    lock_test_id: uuid.UUID | None
    n: int
    tier: str
    relation: str
    parent_id: uuid.UUID | None
    state: str
    error: str | None
    media_id: uuid.UUID | None
    model_id: str
    provider_id: str
    seed: int | None
    chosen: bool
    needs_look: bool
    needs_look_reasons: list[dict[str, Any]]
    quote_id: uuid.UUID | None
    run_id: uuid.UUID | None
    created_at: dt.datetime


class LineageOut(KeyframeOut):
    prompt_typed: str
    prompt_sent: str
    prompt_parts: list[dict[str, Any]]
    lint: list[dict[str, Any]]
    chips: list[dict[str, Any]]
    references: list[dict[str, Any]]
    lock_versions: dict[str, Any]
    settings: dict[str, Any]
    licence_ack: dict[str, Any] | None
    prompt_version_id: uuid.UUID | None
    earlier: list[KeyframeOut]
    later: list[KeyframeOut]
    trace_id: uuid.UUID | None = None  # the generation run's trace (learning-loop); None for guests
    prompt_key: str | None = None  # the library prompt and version that made it (learning-loop); None for guests
    prompt_version_label: str | None = None


class QuoteStarted(BaseModel):
    quote: QuoteOut
    started: bool = Field(description="True when the quote was free and its runs were queued at once.")


def is_guest(db, auth: Auth, project_id: uuid.UUID) -> bool:
    from studio.people import shares
    return shares.is_guest(shares._effective_role(db, auth, project_id))


def k_out(k: Keyframe, chosen_id: uuid.UUID | None = None, guest: bool = False) -> KeyframeOut:
    """A guest (client) sees the picture, its place in the shot and its state; the model, seed, quote, run,
    error and needs-a-look reasons are the team's working material."""
    if guest:
        return KeyframeOut(id=k.id, project_id=k.project_id, shot_id=k.shot_id, lock_test_id=None, n=k.n,
                           tier=k.tier, relation=k.relation, parent_id=k.parent_id, state=k.state, error=None,
                           media_id=k.media_id, model_id="", provider_id="", seed=None,
                           chosen=chosen_id is not None and chosen_id == k.id, needs_look=False,
                           needs_look_reasons=[], quote_id=None, run_id=None, created_at=k.created_at)
    return KeyframeOut(id=k.id, project_id=k.project_id, shot_id=k.shot_id, lock_test_id=k.lock_test_id, n=k.n,
                       tier=k.tier, relation=k.relation, parent_id=k.parent_id, state=k.state, error=k.error,
                       media_id=k.media_id, model_id=k.model_id, provider_id=k.provider_id, seed=k.seed,
                       chosen=chosen_id is not None and chosen_id == k.id, needs_look=k.needs_look,
                       needs_look_reasons=k.needs_look_reasons or [], quote_id=k.quote_id, run_id=k.run_id,
                       created_at=k.created_at)


def _shot(db, auth: Auth, shot_id: uuid.UUID):
    from studio.preproduction.shots import load_shot
    return load_shot(db, auth, shot_id)


def _keyframe(db, auth: Auth, keyframe_id: uuid.UUID) -> tuple[Keyframe, Any]:
    k = db.get(Keyframe, keyframe_id)
    if k is None:
        raise not_found("No such keyframe.")
    project = load_project(db, auth, k.project_id)
    if k.shot_id is not None:
        _shot(db, auth, k.shot_id)  # a client sees keyframes only of shots shared with them
    return k, project


def _started(db, auth: Auth, q) -> QuoteStarted:
    return QuoteStarted(quote=quote_out(db, auth, q), started=q.state == "accepted")


@router.post("/shots/{shot_id}/keyframes/quote", openapi_extra={"x-agent-tool": {"name": "generate_keyframes", "kind": "write", "quote": True, "summary": "Render draft keyframes for shot {shot_id}"}}, status_code=201)
@activity.logged
def quote_drafts(shot_id: uuid.UUID, body: DraftsIn, auth: ItemRun, db: DBDep) -> QuoteStarted:
    shot = _shot(db, auth, shot_id)
    project = load_project(db, auth, shot.project_id)
    q = keyframes.quote_drafts(db, auth, project, shot, count=body.count, model_id=body.model_id,
                               typed_prompt=body.prompt, chip_keys=body.chips, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", perms.QUOTE, q.id,
                    f"{auth.user.name} asked for {body.count} draft keyframe{'s' if body.count != 1 else ''} "
                    f"of shot {shot.code}", {"shot_id": str(shot.id), "total_usd": str(q.total_usd)})
    return _started(db, auth, q)


@router.post("/keyframes/{keyframe_id}/final/quote", status_code=201)
@activity.logged
def quote_final(keyframe_id: uuid.UUID, body: FinalIn, auth: ItemRun, db: DBDep) -> QuoteStarted:
    k, project = _keyframe(db, auth, keyframe_id)
    if k.shot_id is None:
        raise keyframes.refused("choose_a_draft", keyframes.CHOOSE_A_DRAFT)
    shot = _shot(db, auth, k.shot_id)
    q = keyframes.quote_final(db, auth, project, shot, k, model_id=body.model_id, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", perms.QUOTE, q.id,
                    f"{auth.user.name} asked for the final keyframe of shot {shot.code} from draft {k.n}",
                    {"shot_id": str(shot.id), "draft_id": str(k.id), "total_usd": str(q.total_usd)})
    return _started(db, auth, q)


@router.post("/shots/{shot_id}/keyframes/final/quote", openapi_extra={"x-agent-tool": {"name": "generate_final_keyframe", "kind": "write", "quote": True, "summary": "Render the final keyframe for shot {shot_id}"}}, status_code=201)
@activity.logged
def quote_final_for_shot(shot_id: uuid.UUID, body: FinalIn, auth: ItemRun, db: DBDep) -> QuoteStarted:
    """The final of the shot's chosen draft; refused with "choose a draft first" when there is none."""
    shot = _shot(db, auth, shot_id)
    k = db.get(Keyframe, shot.chosen_keyframe_id) if shot.chosen_keyframe_id else None
    if k is None or k.tier != "draft":
        raise keyframes.refused("choose_a_draft", keyframes.CHOOSE_A_DRAFT)
    return quote_final(k.id, body, auth, db)


@router.post("/keyframes/{keyframe_id}/reroll/quote", status_code=201)
@activity.logged
def quote_reroll(keyframe_id: uuid.UUID, auth: ItemRun, db: DBDep, body: FinalIn | None = None) -> QuoteStarted:
    k, project = _keyframe(db, auth, keyframe_id)
    q = keyframes.quote_reroll(db, auth, project, k, via=via_of(auth, (body or FinalIn()).via))
    activity.record(db, auth, project.id, "quoted", perms.QUOTE, q.id,
                    f"{auth.user.name} asked for a re-roll of keyframe {k.n}", {"source_id": str(k.id)})
    return _started(db, auth, q)


@router.post("/locks/{lock_id}/tests/generate/quote", status_code=201)
@activity.logged
def quote_lock_tests(lock_id: uuid.UUID, body: LockTestsIn, auth: ItemRun, db: DBDep) -> QuoteStarted:
    from studio.preproduction.models import CharacterLock, LibraryAsset
    lock = db.get(CharacterLock, lock_id)
    asset = db.get(LibraryAsset, lock.asset_id) if lock else None
    if lock is None or asset is None:
        raise not_found("No such lock.")
    project_id = asset.project_id or body.project_id
    if project_id is None:
        raise keyframes.refused("project_required", "Say which project these test images are for.", 422)
    if asset.project_id is not None and body.project_id is not None and body.project_id != asset.project_id:
        raise not_found("No such lock.")
    project = load_project(db, auth, project_id)
    q = keyframes.quote_lock_tests(db, auth, project, lock, model_id=body.model_id, via=via_of(auth, body.via))
    activity.record(db, auth, project.id, "quoted", perms.QUOTE, q.id,
                    f"{auth.user.name} asked for test images of {asset.name} lock v{lock.n}", {"lock_id": str(lock.id)})
    return _started(db, auth, q)


class PromptPreview(BaseModel):
    prompt_typed: str
    prompt_sent: str
    parts: list[dict[str, Any]]
    lint: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    chips: list[dict[str, Any]]
    lock_versions: dict[str, Any]
    references: list[dict[str, Any]]
    model_id: str | None
    gate_closed: dict[str, Any] | None = Field(description="Set when Gate D would refuse the quote, with what it misses.")


@router.get("/shots/{shot_id}/keyframes/prompt")
def prompt_preview(shot_id: uuid.UUID, auth: ItemView, db: DBDep, prompt: str | None = None,
                   chips: str | None = None, model_id: str | None = None) -> PromptPreview:
    """The prompt parts with their sources and the lint warnings, before "Get quote". `chips` is a comma
    list of `pack/entry` keys (leave out for the shot plan's; send it empty for none)."""
    shot = _shot(db, auth, shot_id)
    project = load_project(db, auth, shot.project_id)
    if is_guest(db, auth, project.id):
        raise keyframes.refused("forbidden", "The prompt is the team's working material.", 403,
                                permission="content.edit")
    keys = None if chips is None else [c.strip() for c in chips.split(",") if c.strip()]
    return PromptPreview(**keyframes.preview(db, auth, project, shot, typed_prompt=prompt or None, chip_keys=keys,
                                             model_id=model_id))


@router.get("/shots/{shot_id}/keyframes", openapi_extra={"x-agent-tool": {"name": "list_keyframes", "kind": "read", "summary": "List the keyframes of shot {shot_id}"}})
def list_keyframes(shot_id: uuid.UUID, auth: ItemView, db: DBDep) -> list[KeyframeOut]:
    shot = _shot(db, auth, shot_id)
    guest = is_guest(db, auth, shot.project_id)
    return [k_out(k, shot.chosen_keyframe_id, guest) for k in keyframes.for_shot(db, shot.id)]


@router.get("/keyframes/{keyframe_id}", openapi_extra={"x-agent-tool": {"name": "get_keyframe", "kind": "read", "summary": "Open keyframe {keyframe_id}"}})
def get_keyframe(keyframe_id: uuid.UUID, auth: ItemView, db: DBDep) -> LineageOut:
    k, project = _keyframe(db, auth, keyframe_id)
    guest = is_guest(db, auth, project.id)
    keyframes.sync_states(db, [k])
    keyframes.refresh_needs_look(db, [k])
    chosen = None
    if k.shot_id is not None:
        from studio.preproduction.models import Shot
        chosen = db.get(Shot, k.shot_id).chosen_keyframe_id
    if guest:  # lineage (prompt, chips, references, locks, settings, licence) stays with the team
        return LineageOut(**k_out(k, chosen, True).model_dump(), prompt_typed="", prompt_sent="", prompt_parts=[],
                          lint=[], chips=[], references=[], lock_versions={}, settings={}, licence_ack=None,
                          prompt_version_id=None,
                          earlier=[k_out(x, chosen, True) for x in keyframes.earlier(db, k)],
                          later=[k_out(x, chosen, True) for x in keyframes.later(db, k)])
    lint = [w.as_dict() for w in prompt_lint.lint(keyframes._from_keyframe(k).parts)]
    base = k_out(k, chosen).model_dump()
    return LineageOut(**base, prompt_typed=k.prompt_typed, prompt_sent=k.prompt_sent,
                      prompt_parts=k.prompt_parts or [], lint=lint, chips=k.chips or [], references=k.references or [],
                      lock_versions=k.lock_versions or {}, settings=k.settings or {}, licence_ack=k.licence_ack,
                      prompt_version_id=k.prompt_version_id,
                      earlier=[k_out(x, chosen) for x in keyframes.earlier(db, k)],
                      later=[k_out(x, chosen) for x in keyframes.later(db, k)], trace_id=_trace_id(db, k.run_id),
                      **_prompt_of(db, k.prompt_version_id))


def _prompt_of(db, version_id):
    from studio.learning.links import prompt_of
    return prompt_of(db, version_id)


def _trace_id(db, run_id):
    from studio.learning.links import run_trace_id
    return run_trace_id(db, run_id)


@router.post("/shots/{shot_id}/keyframes/{keyframe_id}/choose")
@activity.logged
def choose_keyframe(shot_id: uuid.UUID, keyframe_id: uuid.UUID, auth: ItemEdit, db: DBDep) -> KeyframeOut:
    shot = _shot(db, auth, shot_id)
    k = db.get(Keyframe, keyframe_id)
    if k is None or k.shot_id != shot.id:
        raise not_found("No such keyframe.")
    keyframes.choose(db, shot, k)
    activity.record(db, auth, shot.project_id, "chose", perms.KEYFRAME, k.id,
                    f"{auth.user.name} chose {k.tier} keyframe {k.n} for shot {shot.code}", {"shot_id": str(shot.id)})
    return k_out(k, shot.chosen_keyframe_id)
