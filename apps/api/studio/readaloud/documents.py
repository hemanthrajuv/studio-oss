# SPDX-License-Identifier: AGPL-3.0-or-later
"""The documents that can be read aloud, loaded with the reader's permissions.

  version   a premise or script version (work_versions): a script reads as Fountain, others as Markdown
  critique  a critique of a script version (critiques.body_md), read as Markdown

Anything the person may not read answers NotFound (404), exactly as if it did not exist.
"""
from __future__ import annotations

import dataclasses
import uuid
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session as DB

from studio.readaloud.split import DocFormat

DocType = Literal["version", "critique"]
FOUNTAIN_KINDS = {"script"}


class NotFound(LookupError):
    pass


@dataclasses.dataclass
class Document:
    doc_type: DocType
    doc_id: uuid.UUID
    project_id: uuid.UUID
    body: str
    fmt: DocFormat


VERSION_ITEM_TYPES = {"premise": "premise_version", "script": "script_version"}
CRITIQUE_ITEM_TYPE = "critique"


def _can_see(db: DB, auth, project_id: uuid.UUID, item_type: str, item_id: uuid.UUID) -> bool:
    from studio.people import shares
    return shares.can_see(db, auth, project_id, item_type, item_id)


def load(db: DB, auth, project_id: uuid.UUID, doc_type: DocType, doc_id: uuid.UUID) -> Document:
    """The document in this project, if this person may see it (row-level security limits it to the
    company; guests see only what was shared with them, through people-and-roles' shares). A critique
    is visible when it, or the script version it is about, is visible."""
    if doc_type == "version":
        row = db.execute(text("""
            select v.body, i.kind from work_versions v join work_items i on i.id = v.item_id
            where v.id = :d and v.project_id = :p"""), {"d": doc_id, "p": project_id}).first()
        if row is None or not _can_see(db, auth, project_id, VERSION_ITEM_TYPES.get(row.kind, row.kind), doc_id):
            raise NotFound("Version not found.")
        return Document(doc_type, doc_id, project_id, row.body,
                        "fountain" if row.kind in FOUNTAIN_KINDS else "markdown")
    if doc_type == "critique":
        row = db.execute(text("""
            select c.body_md, c.version_id from critiques c
            where c.id = :d and c.project_id = :p"""), {"d": doc_id, "p": project_id}).first()
        if row is None or not (_can_see(db, auth, project_id, CRITIQUE_ITEM_TYPE, doc_id)
                               or _can_see(db, auth, project_id, "script_version", row.version_id)):
            raise NotFound("Critique not found.")
        return Document(doc_type, doc_id, project_id, row.body_md, "markdown")
    raise NotFound("Unknown document type.")
