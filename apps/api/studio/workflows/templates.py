# SPDX-License-Identifier: AGPL-3.0-or-later
"""Workflow templates: the code-defined built-in Film pipeline and the company's own templates, whose
versions are append-only.

The built-in is not a row: every company sees it as `builtin:film-pipeline`, version 1 for this release,
read-only. Cloning copies a version's definition into a new template (version 1) that records its source.
A new version must name the version it was edited from (`base_version`); a stale one is a 409 naming the
latest. Definitions pass `definition.validate` before they are stored (422 with the problems otherwise).
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import func, select

from studio.projects.errors import ApiError
from studio.workflows import definition
from studio.workflows.models import WorkflowTemplate, WorkflowTemplateVersion

BUILTIN_ID = "builtin:film-pipeline"
BUILTIN_VERSION = 1
BUILTIN_NAME = "Film pipeline"
BUILTIN_DESCRIPTION = ("The standard stages: premise, script, critique, breakdown, cards, references and "
                       "keyframes, with a human gate wherever the stage has one (Gates A to D).")


def builtin_definition() -> dict[str, Any]:
    def s(key, kind, *, after=(), inputs=None, gate=None, title=None, **extra):
        return {"key": key, "kind": kind, "title": title, "after": list(after), "inputs": inputs or {},
                "gate": gate or {"type": "none"}, **extra}
    return definition.validate({
        "schema": definition.SCHEMA,
        "steps": [
            s("premise", "dev.premise.draft", title="Premise", inputs={"idea": "project.idea"},
              gate={"type": "human", "stage_gate": "Gate A", "rubric_id": "story-rubric", "pass_score": 0.7}),
            s("script", "dev.script.draft", title="Script", after=["premise"],
              inputs={"premise": "steps.premise.output"},
              gate={"type": "human", "stage_gate": "Gate B", "rubric_id": "story-rubric", "pass_score": 0.7}),
            s("critique", "dev.script.critique", title="Critique", after=["script"],
              inputs={"script": "steps.script.output"}),
            s("breakdown", "dev.breakdown.draft", title="Breakdown", after=["script"],
              inputs={"script": "steps.script.output"}, gate={"type": "human", "stage_gate": "Gate C"}),
            s("cards", "pre.cards.draft", title="Cards", after=["breakdown"],
              inputs={"breakdown": "steps.breakdown.output"}),
            s("references", "pre.references.research", title="References", after=["cards"],
              inputs={"cards": "steps.cards.output"}, gate={"type": "human", "stage_gate": "Gate D"}),
            s("keyframes", "gen.keyframes.draft", title="Draft keyframes", after=["references"],
              inputs={"shots": "project.shots"}, settings={"count": 2}),
            s("finals", "gen.keyframes.final", title="Final keyframes", after=["keyframes"],
              inputs={"keyframes": "steps.keyframes.output"}),
        ],
        "defaults": {"max_rounds": 3},
    }).dump()


def refused(status_code: int, error: str, detail: str, **extra) -> ApiError:
    return ApiError(status_code, error, detail, **extra)


def not_found() -> ApiError:
    return refused(status.HTTP_404_NOT_FOUND, "not_found", "No such workflow template.")


def validated(db, raw: Any) -> dict[str, Any]:
    try:
        return definition.validate(raw, db=db).dump()
    except definition.DefinitionError as e:
        raise refused(422, "invalid_definition", f"The workflow definition is not valid: {e}",
                      problems=e.problems) from None


# --- reading ---------------------------------------------------------------------------------------------

def _builtin_summary() -> dict[str, Any]:
    return {"id": BUILTIN_ID, "name": BUILTIN_NAME, "description": BUILTIN_DESCRIPTION, "builtin": True,
            "latest_version": BUILTIN_VERSION, "version_count": 1, "source_template_id": None,
            "source_version": None, "archived": False, "updated_at": None}


def _summary(db, t: WorkflowTemplate) -> dict[str, Any]:
    n, last = db.execute(select(func.max(WorkflowTemplateVersion.version), func.max(WorkflowTemplateVersion.created_at))
                         .where(WorkflowTemplateVersion.template_id == t.id)).one()
    return {"id": str(t.id), "name": t.name, "description": t.description, "builtin": False,
            "latest_version": n or 0, "version_count": n or 0, "source_template_id": t.source_template_id,
            "source_version": t.source_version, "archived": t.archived_at is not None,
            "updated_at": (last or t.updated_at).isoformat()}


def listing(db, *, archived: bool = False) -> list[dict[str, Any]]:
    q = select(WorkflowTemplate).order_by(WorkflowTemplate.name, WorkflowTemplate.created_at)
    if not archived:
        q = q.where(WorkflowTemplate.archived_at.is_(None))
    return [_builtin_summary()] + [_summary(db, t) for t in db.scalars(q)]


def row(db, template_id: str, *, lock: bool = False) -> WorkflowTemplate:
    try:
        tid = uuid.UUID(str(template_id))
    except ValueError:
        raise not_found() from None
    t = db.get(WorkflowTemplate, tid, with_for_update=lock)
    if t is None:  # another company's template is invisible (row-level security): 404, never 403
        raise not_found()
    return t


def _version_out(v: WorkflowTemplateVersion | None, *, builtin: bool = False) -> dict[str, Any]:
    if builtin:
        return {"version": BUILTIN_VERSION, "id": None, "definition": builtin_definition(), "note": "Built in.",
                "created_by": None, "created_at": None}
    return {"version": v.version, "id": str(v.id), "definition": v.definition, "note": v.note,
            "created_by": str(v.created_by) if v.created_by else None, "created_at": v.created_at.isoformat()}


def versions(db, t: WorkflowTemplate) -> list[WorkflowTemplateVersion]:
    return list(db.scalars(select(WorkflowTemplateVersion).where(WorkflowTemplateVersion.template_id == t.id)
                           .order_by(WorkflowTemplateVersion.version)))


def detail(db, template_id: str) -> dict[str, Any]:
    if template_id == BUILTIN_ID:
        return {**_builtin_summary(), "versions": [_version_out(None, builtin=True)]}
    t = row(db, template_id)
    return {**_summary(db, t), "versions": [_version_out(v) for v in versions(db, t)]}


def version(db, template_id: str, n: int) -> dict[str, Any]:
    if template_id == BUILTIN_ID:
        if n != BUILTIN_VERSION:
            raise refused(404, "not_found", "The built-in template has only version 1.")
        return {"template_id": BUILTIN_ID, **_version_out(None, builtin=True)}
    t = row(db, template_id)
    v = db.scalar(select(WorkflowTemplateVersion).where(WorkflowTemplateVersion.template_id == t.id,
                                                        WorkflowTemplateVersion.version == n))
    if v is None:
        raise refused(404, "not_found", f"This template has no version {n}.")
    return {"template_id": str(t.id), **_version_out(v)}


def pinned(db, template_id: str, n: int | None) -> dict[str, Any]:
    """{template_ref, version_id, version, name, definition} of a version (the latest when n is None)."""
    if template_id == BUILTIN_ID:
        if n not in (None, BUILTIN_VERSION):
            raise refused(404, "not_found", "The built-in template has only version 1.")
        return {"template_ref": BUILTIN_ID, "version_id": None, "version": BUILTIN_VERSION, "name": BUILTIN_NAME,
                "definition": builtin_definition()}
    t = row(db, template_id)
    if t.archived_at is not None:
        raise refused(409, "archived", "This template is archived.")
    q = select(WorkflowTemplateVersion).where(WorkflowTemplateVersion.template_id == t.id)
    q = q.where(WorkflowTemplateVersion.version == n) if n else q.order_by(WorkflowTemplateVersion.version.desc())
    v = db.scalars(q.limit(1)).first()
    if v is None:
        raise refused(404, "not_found", f"This template has no version {n}.")
    return {"template_ref": str(t.id), "version_id": v.id, "version": v.version, "name": t.name,
            "definition": v.definition}


# --- writing ---------------------------------------------------------------------------------------------

def _add_version(db, t: WorkflowTemplate, n: int, defn: dict, note: str, by: uuid.UUID) -> WorkflowTemplateVersion:
    v = WorkflowTemplateVersion(company_id=t.company_id, template_id=t.id, version=n, definition=defn,
                                note=note.strip(), created_by=by)
    db.add(v)
    t.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return v


def create(db, auth, *, name: str | None, description: str, raw: Any | None, source_id: str | None,
           source_version: int | None, note: str) -> WorkflowTemplate:
    if source_id is not None:
        src = pinned(db, source_id, source_version)
        defn = validated(db, src["definition"])
        name = (name or "").strip() or f"{src['name']} (copy)"
        source = (src["template_ref"], src["version"])
        note = note.strip() or f"Cloned from {src['name']} v{src['version']}."
    else:
        if raw is None:
            raise refused(422, "definition_required", "Give a definition, or a source template to clone.")
        defn = validated(db, raw)
        source = (None, None)
        if not (name or "").strip():
            raise refused(422, "name_required", "Name the template.")
    t = WorkflowTemplate(company_id=auth.company_id, name=name.strip()[:200], description=description.strip(),
                         source_template_id=source[0], source_version=source[1], created_by=auth.user.id)
    db.add(t)
    db.flush()
    _add_version(db, t, 1, defn, note, auth.user.id)
    return t


def new_version(db, auth, template_id: str, *, base_version: int, raw: Any, note: str) -> WorkflowTemplateVersion:
    if template_id == BUILTIN_ID:
        raise refused(409, "builtin_read_only", "The Film pipeline template is built in and cannot be changed. "
                                                "Clone it to make your own.", clone={"source_id": BUILTIN_ID,
                                                                                    "source_version": BUILTIN_VERSION})
    t = row(db, template_id, lock=True)
    if t.archived_at is not None:
        raise refused(409, "archived", "This template is archived.")
    latest = db.scalar(select(func.max(WorkflowTemplateVersion.version))
                       .where(WorkflowTemplateVersion.template_id == t.id)) or 0
    if base_version != latest:
        raise refused(409, "version_conflict", f"This template has changed since version {base_version}: the latest "
                                               f"is version {latest}.", latest=version(db, str(t.id), latest))
    return _add_version(db, t, latest + 1, validated(db, raw), note, auth.user.id)


def archive(db, template_id: str) -> WorkflowTemplate:
    if template_id == BUILTIN_ID:
        raise refused(409, "builtin_read_only", "The built-in template cannot be archived.")
    t = row(db, template_id, lock=True)
    if t.archived_at is None:
        t.archived_at = dt.datetime.now(dt.UTC)
        db.flush()
    return t
