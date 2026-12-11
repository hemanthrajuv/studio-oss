# SPDX-License-Identifier: AGPL-3.0-or-later
"""Breakdown routes: read the breakdown, run it (job), and add, edit, remove or relink elements (each a
new version by the person). Version reads, notes and approval use development-stages' version routes."""
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, load_project, require
from studio.jobs import queue
from studio.people import shares
from studio.preproduction.breakdown import merge, service
from studio.projects import activity
from studio.schemas import JobOut
from studio.writing import docs
from studio.writing.models import WorkVersion

router = APIRouter(tags=["breakdown"])

View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("content.edit"))]


def _version(v: WorkVersion | None) -> dict | None:
    if v is None:
        return None
    return {"id": str(v.id), "n": v.n, "role": v.role, "by_model": v.by_model,
            "by_user_id": str(v.by_user_id) if v.by_user_id else None, "changes": v.changes,
            "created_at": v.created_at.isoformat() if getattr(v, "created_at", None) else None,
            "based_on": v.based_on, "data": v.data, "body": v.body}


@router.get("/projects/{project_id}/breakdown")
def get_breakdown(project_id: uuid.UUID, auth: View, db: DBDep) -> dict[str, Any]:
    """The latest breakdown version with its elements, the model's budgets beside server counts, the
    audit, the approval state and the script version it was drawn from."""
    project = load_project(db, auth, project_id)
    it = service.item(db, project.id)
    latest = docs.latest(db, it.id) if it is not None else None
    if latest is not None and not shares.can_see(db, auth, project.id, service.VERSION_ITEM, latest.id):
        latest = None
    script = service.approved_script(db, project.id)
    out: dict[str, Any] = {"item_id": str(it.id) if it else None, "status": "empty", "needs_a_look_reason": None,
                           "approved_version_id": None, "version": _version(latest), "elements": [],
                           "budgets": None, "counts": None, "audit": [],
                           "script_version_id": str(script.id) if script else None}
    if it is None or latest is None:
        return out
    running = _running(db, project.id)
    out.update(status="working" if running else docs.status(db, it),
               needs_a_look_reason=docs.needs_a_look_reason(db, it, latest),
               approved_version_id=str(it.approved_version_id) if it.approved_version_id else None,
               elements=[service.element_out(e) for e in merge.elements(db, project.id)
                         if e.removed or e.last_version == latest.n or e.origin == "you"],
               budgets=(latest.data or {}).get("budgets"), counts=merge.counts(latest.data or {}),
               audit=(latest.data or {}).get("audit", []))
    return out


@router.get("/projects/{project_id}/breakdown/versions")
def list_versions(project_id: uuid.UUID, auth: View, db: DBDep) -> list[dict]:
    """Every breakdown version, oldest first, in development-stages' version row shape (the generic
    `/items/{kind}/versions` route serves premise and script only)."""
    from studio.writing.service import people, version_row, visible_versions
    project = load_project(db, auth, project_id)
    it = service.item(db, project.id)
    if it is None:
        return []
    vs = visible_versions(db, auth, project, service.KIND, docs.versions(db, it.id))
    names = people(db, (v.by_user_id for v in vs))
    return [version_row(v, it.approved_version_id, names) for v in vs]


def _running(db, project_id: uuid.UUID) -> bool:
    from sqlalchemy import text
    return db.scalar(text("SELECT 1 FROM jobs WHERE project_id = :p AND kind = :k AND state IN ('queued', 'running') "
                          "LIMIT 1"), {"p": project_id, "k": service.JOB}) is not None


class RunIn(BaseModel):
    max_cost_usd: float | None = Field(default=None, ge=0)


@router.post("/projects/{project_id}/breakdown/runs", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
@activity.not_logged("queues a job; the job records the version it writes")
def run_breakdown(project_id: uuid.UUID, body: RunIn, auth: Edit, db: DBDep):
    """Queue a breakdown of the approved script (a re-run when one exists, answering its open notes)."""
    from studio.writing import quote
    project = load_project(db, auth, project_id)
    script = service.require_script(db, project.id)
    if _running(db, project.id):
        from studio.projects.errors import ApiError
        raise ApiError(status.HTTP_409_CONFLICT, "running", "A breakdown is already being written.")
    p, _, _ = service.prompt(db, project, script)
    model = quote.writing_model()
    quote.check(service.JOB, model, p.input_chars, body.max_cost_usd)
    it = service.ensure_item(db, project)
    return queue.enqueue(db, project.company_id, service.JOB,
                         {"item_id": str(it.id), "script_version_id": str(script.id), "model": model,
                          "max_cost_usd": body.max_cost_usd}, project_id=project.id, created_by=auth.user.id)


class ElementIn(BaseModel):
    kind: Literal["scene", "beat", "character", "location", "prop"]
    data: dict[str, Any]
    parent_key: str | None = Field(default=None, max_length=100)


class ElementPatch(BaseModel):
    data: dict[str, Any] | None = None
    asset_id: uuid.UUID | None = None


def _done(db, auth, project, v: WorkVersion, verb: str, el, summary: str) -> dict:
    activity.record(db, auth, project.id, verb, service.VERSION_ITEM, v.id,
                    f"{auth.user.name} {summary} (breakdown v{v.n})", {"n": v.n, "element_id": str(el.id)})
    return {"element": service.element_out(el), "version": _version(v)}


@router.post("/projects/{project_id}/breakdown/elements", status_code=status.HTTP_201_CREATED)
@activity.logged
def add_element(project_id: uuid.UUID, body: ElementIn, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    el, v = service.add_element(db, auth, project, body.kind, body.data, body.parent_key)
    return _done(db, auth, project, v, "created", el, f"added {merge.label(el.kind, el.data, el.key).lower()}")


@router.patch("/projects/{project_id}/breakdown/elements/{element_id}")
@activity.logged
def edit_element(project_id: uuid.UUID, element_id: uuid.UUID, body: ElementPatch, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    el = service.load_element(db, project.id, element_id)
    set_asset = "asset_id" in body.model_fields_set
    v = service.edit_element(db, auth, project, el, body.data, body.asset_id, set_asset)
    return _done(db, auth, project, v, "updated", el, f"edited {merge.label(el.kind, el.data, el.key).lower()}")


@router.delete("/projects/{project_id}/breakdown/elements/{element_id}")
@activity.logged
def remove_element(project_id: uuid.UUID, element_id: uuid.UUID, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    el = service.load_element(db, project.id, element_id)
    v = service.remove_element(db, auth, project, el)
    return _done(db, auth, project, v, "deleted", el, f"removed {merge.label(el.kind, el.data, el.key).lower()}")


# GET /projects/{pid}/writing/estimate?action=breakdown quotes a run before it is queued.
from studio.writing.service import estimator  # noqa: E402


@estimator("breakdown")
def _estimate(db, project, version_id) -> tuple[str, int]:
    p, _, _ = service.prompt(db, project, service.require_script(db, project.id))
    return service.JOB, p.input_chars
