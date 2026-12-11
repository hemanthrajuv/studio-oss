# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rendered prompts are stored once per company in `prompt_snapshots`, deduplicated by sha256."""
from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session as DB


def digest(system: str, task: str) -> str:
    return hashlib.sha256(f"{system}\x00{task}".encode()).hexdigest()


SNAPSHOT_BOUNDARY = "0" * 12  # untrusted blocks are stored with a fixed boundary so equal prompts share a row


def store(db: DB, company_id: uuid.UUID, system: str, task) -> uuid.UUID:
    """The id of the snapshot holding exactly this system and task prompt, adding it if new. A task of
    parts is stored as the model reads it, its untrusted blocks under a fixed boundary."""
    if not isinstance(task, str):
        from studio.llm import untrusted
        task = untrusted.render(task, boundary=SNAPSHOT_BOUNDARY)[0]
    sha = digest(system, task)
    new_id = db.scalar(text(
        "INSERT INTO prompt_snapshots (company_id, sha256, system, task) "
        "VALUES (:c, :s, :sys, :task) ON CONFLICT (company_id, sha256) DO NOTHING RETURNING id"),
        {"c": company_id, "s": sha, "sys": system, "task": task})
    if new_id:
        return new_id
    return db.scalar(text("SELECT id FROM prompt_snapshots WHERE company_id = :c AND sha256 = :s"),
                     {"c": company_id, "s": sha})
