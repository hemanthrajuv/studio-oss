# SPDX-License-Identifier: AGPL-3.0-or-later
"""Starting a reading: split the document, choose the start paragraph, and with a voice server stop
the person's previous reading and queue `readaloud.voice` for this one."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Job
from studio.jobs import queue
from studio.readaloud.jobs import KIND
from studio.readaloud.split import DocFormat, Paragraph, split
from studio.readaloud.voices import get_voice


def start_index(paragraphs: list[Paragraph], start: int | None, start_line: int | None) -> int:
    """The paragraph to start at: `start` as given, or the paragraph containing `start_line`, or the
    first one after it (the last one when the line is past the end)."""
    if not paragraphs:
        return 0
    if start_line is not None:
        for p in paragraphs:
            if p.line_from <= start_line <= p.line_to or p.line_from > start_line:
                return p.index
        return paragraphs[-1].index
    return min(max(start or 0, 0), len(paragraphs) - 1)


def cancel_previous(db: DB, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Stop the person's unfinished readings in this company (what they voiced stays cached)."""
    jobs = db.scalars(select(Job).where(Job.kind == KIND, Job.created_by == user_id,
                                        Job.state.in_(("queued", "running")))).all()
    return [j.id for j in jobs if queue.cancel(db, j)]


def start_reading(db: DB, *, company_id: uuid.UUID, project_id: uuid.UUID, user_id: uuid.UUID,
                  doc_type: str, doc_id: uuid.UUID, body: str, fmt: DocFormat,
                  start: int | None = None, start_line: int | None = None) -> dict:
    paragraphs = split(body, fmt)
    first = start_index(paragraphs, start, start_line)
    voice = get_voice()
    job_id = None
    if voice.server and paragraphs:
        cancel_previous(db, user_id)
        job = queue.enqueue(db, company_id, KIND,
                            {"texts": [p.text for p in paragraphs], "start": first,
                             "doc_type": doc_type, "doc_id": str(doc_id)},
                            project_id=project_id, created_by=user_id)
        job_id = job.id
    return {"voice": "http" if voice.server and voice.name == "http" else voice.name,
            "job_id": job_id, "start": first, "paragraphs": [p.public() for p in paragraphs]}
