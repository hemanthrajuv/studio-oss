# SPDX-License-Identifier: AGPL-3.0-or-later
"""ComfyUI workflow templates: the built-ins (read only) and the workspace's own (create, edit)."""
from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from studio.deps import Auth, DBDep, not_found, require
from studio.generation import perms
from studio.generation.models import ComfyWorkflow
from studio.generation.providers.comfyui import templates

router = APIRouter(tags=["providers"])
Manage = Annotated[Auth, Depends(require(perms.PROVIDERS_MANAGE, project_param=None))]


class WorkflowOut(BaseModel):
    id: str | None
    name: str
    model_id: str
    label: str
    kind: str
    operation: str
    origin: str
    version: int
    max_refs: int
    default_gpu_seconds: float
    defaults: dict[str, Any]
    graph: dict[str, Any]
    bindings: dict[str, Any]


class WorkflowPatch(BaseModel):
    label: str | None = None
    operation: str | None = None
    max_refs: int | None = None
    default_gpu_seconds: float | None = None
    defaults: dict[str, Any] | None = None
    graph: dict[str, Any] | None = None
    bindings: templates.Bindings | None = None


def _out(t: templates.Template) -> WorkflowOut:
    return WorkflowOut(id=t.id, name=t.name, model_id=t.model_id, label=t.label or t.name, kind=t.kind,
                       operation=t.operation, origin=t.origin, version=t.version, max_refs=t.max_refs,
                       default_gpu_seconds=t.default_gpu_seconds, defaults=t.defaults, graph=t.graph,
                       bindings=t.bindings.model_dump())


def _check(t: templates.Template) -> None:
    try:
        t.validate_graph()
    except templates.TemplateError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"The template does not fit its graph: {e}") from e


def _row(db, auth: Auth, workflow_id: uuid.UUID) -> ComfyWorkflow:
    row = db.get(ComfyWorkflow, workflow_id)
    if row is None or row.company_id != auth.company_id:
        raise not_found("No such workflow template.")
    return row


@router.get("/providers/comfyui/workflows", response_model=list[WorkflowOut])
def list_workflows(auth: Manage, db: DBDep) -> list[WorkflowOut]:
    """Built-in templates first, then the workspace's own."""
    rows = db.scalars(select(ComfyWorkflow).where(ComfyWorkflow.company_id == auth.company_id)
                      .order_by(ComfyWorkflow.name))
    return [_out(t) for t in templates.builtins().values()] + [_out(templates.from_row(r)) for r in rows]


@router.get("/providers/comfyui/workflows/{workflow_id}", response_model=WorkflowOut)
def get_workflow(workflow_id: uuid.UUID, auth: Manage, db: DBDep) -> WorkflowOut:
    return _out(templates.from_row(_row(db, auth, workflow_id)))


@router.post("/providers/comfyui/workflows", response_model=WorkflowOut, status_code=status.HTTP_201_CREATED)
def create_workflow(body: templates.TemplateIn, auth: Manage, db: DBDep) -> WorkflowOut:
    """Add a template: an API-format graph ('Save (API)' in ComfyUI) and the bindings into it."""
    if body.name in templates.builtins():
        raise HTTPException(status.HTTP_409_CONFLICT, f"{body.name!r} is a built-in template name.")
    if db.scalar(select(ComfyWorkflow.id).where(ComfyWorkflow.company_id == auth.company_id,
                                                ComfyWorkflow.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A template named {body.name!r} already exists.")
    _check(templates.Template(**body.model_dump(), origin="company"))
    row = ComfyWorkflow(company_id=auth.company_id, name=body.name, label=body.label or body.name, kind=body.kind,
                        operation=body.operation, graph=body.graph, bindings=body.bindings.model_dump(),
                        defaults=body.defaults, max_refs=body.max_refs,
                        default_gpu_seconds=body.default_gpu_seconds, created_by=auth.user.id)
    db.add(row)
    db.flush()
    db.refresh(row)
    return _out(templates.from_row(row))


@router.patch("/providers/comfyui/workflows/{workflow_id}", response_model=WorkflowOut)
def update_workflow(workflow_id: uuid.UUID, body: WorkflowPatch, auth: Manage, db: DBDep) -> WorkflowOut:
    """Edit a template. A change to the graph or bindings bumps its version (recorded on every run)."""
    row = _row(db, auth, workflow_id)
    fields = body.model_dump(exclude_unset=True)
    if "bindings" in fields:
        fields["bindings"] = body.bindings.model_dump()
    candidate = templates.from_row(row).model_copy(update={
        k: (templates.Bindings(**v) if k == "bindings" else v) for k, v in fields.items()})
    _check(candidate)
    bump = any(k in fields and fields[k] != getattr(row, k) for k in ("graph", "bindings"))
    for k, v in fields.items():
        setattr(row, k, v)
    if bump:
        row.version = row.version + 1
    db.flush()
    db.refresh(row)
    return _out(templates.from_row(row))
