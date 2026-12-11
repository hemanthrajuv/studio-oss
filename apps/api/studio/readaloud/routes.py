# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-aloud routes: the voice configuration and the person's speed, and (7.2) readings."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from studio.db.models import Job, JobEvent
from studio.deps import Auth, AuthDep, DBDep, load_project, not_found, require
from studio.media import signing
from studio.projects import activity
from studio.readaloud import documents
from studio.readaloud.jobs import KIND
from studio.readaloud.service import start_reading
from studio.readaloud.speed import MAX_SPEED, MIN_SPEED, get_read_speed
from studio.readaloud.voices import BATCH, get_voice

router = APIRouter(tags=["read-aloud"])


class ReadAloudConfig(BaseModel):
    voice: Literal["browser", "http", "fake"]
    server_voice: bool
    read_speed: float
    min_speed: float = MIN_SPEED
    max_speed: float = MAX_SPEED
    batch: int = BATCH


@router.get("/readaloud/config", response_model=ReadAloudConfig)
def readaloud_config(auth: AuthDep, db: DBDep) -> ReadAloudConfig:
    """Which voice reads documents (the browser's own, or the workspace's voice server) and the
    signed-in person's remembered speed."""
    v = get_voice()
    return ReadAloudConfig(voice=v.name, server_voice=v.server, read_speed=get_read_speed(db, auth.user.id))


# --------------------------------------------------------------------------- readings

ProjectView = Annotated[Auth, Depends(require("projects.view"))]


class ReadingStart(BaseModel):
    doc_type: Literal["version", "critique"]
    doc_id: uuid.UUID
    start: int | None = Field(None, ge=0, description="Paragraph index to start at.")
    start_line: int | None = Field(None, ge=1, description="Or: a 1-based line of the document; reading "
                                   "starts at the paragraph holding it, or the first one after it.")


class ParagraphOut(BaseModel):
    index: int
    text: str = Field(description="What is spoken.")
    line_from: int = Field(description="1-based, inclusive, in the document's text.")
    line_to: int
    kind: str


class ReadingOut(BaseModel):
    voice: Literal["browser", "http", "fake"]
    job_id: uuid.UUID | None = Field(description="The readaloud.voice job (server voice only). Its SSE "
                                     "stream sends `voiced` {index, url, cached} per paragraph.")
    start: int
    paragraphs: list[ParagraphOut]


class VoicedOut(BaseModel):
    index: int
    url: str


class ReadingState(BaseModel):
    job_id: uuid.UUID
    state: str
    total: int
    voiced: list[VoicedOut]
    error: str | None = None


def _document(db, auth: Auth, project_id, doc_type, doc_id) -> documents.Document:
    try:
        return documents.load(db, auth, project_id, doc_type, doc_id)
    except documents.NotFound as e:
        raise not_found(str(e)) from None


@router.post("/projects/{project_id}/readings", response_model=ReadingOut,
             responses={404: {"description": "No such document, or not shared with you"}})
@activity.not_logged("listening to a document changes nothing in the project")
def post_reading(project_id: uuid.UUID, body: ReadingStart, auth: ProjectView, db: DBDep) -> ReadingOut:
    """Listen to a document: its paragraphs in reading order and where to start. With a voice server
    configured this also starts voicing from that paragraph (stopping the person's previous reading);
    with the browser voice no job runs and the browser speaks the paragraphs itself."""
    project = load_project(db, auth, project_id)
    doc = _document(db, auth, project.id, body.doc_type, body.doc_id)
    out = start_reading(db, company_id=project.company_id, project_id=project.id, user_id=auth.user.id,
                        doc_type=doc.doc_type, doc_id=doc.doc_id, body=doc.body, fmt=doc.fmt,
                        start=body.start, start_line=body.start_line)
    return ReadingOut(**out)


@router.get("/projects/{project_id}/readings/{job_id}", response_model=ReadingState)
def get_reading(project_id: uuid.UUID, job_id: uuid.UUID, auth: ProjectView, db: DBDep) -> ReadingState:
    """A reading's progress: which paragraphs are voiced so far, with fresh signed URLs."""
    project = load_project(db, auth, project_id)
    job = db.get(Job, job_id)
    if job is None or job.kind != KIND or job.project_id != project.id or job.created_by != auth.user.id:
        raise not_found("Reading not found.")
    voiced: dict[int, str] = {}
    for ev in db.scalars(select(JobEvent).where(JobEvent.job_id == job.id, JobEvent.kind == "voiced")
                         .order_by(JobEvent.id)):
        voiced[ev.payload["index"]] = ev.payload["url"]
    # Re-sign: the URLs in the events expire after an hour.
    fresh = []
    for i, url in sorted(voiced.items()):
        token = url.rsplit("/", 1)[-1]
        asset_id = token.split(".")[0]
        fresh.append(VoicedOut(index=i, url=signing.sign(asset_id)[0]))
    return ReadingState(job_id=job.id, state=job.state, total=len(job.input.get("texts", [])),
                        voiced=fresh, error=job.error)
