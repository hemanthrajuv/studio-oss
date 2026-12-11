# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rejection patterns (learning-loop 5.1/5.2): GET /feedback/clusters and GET /feedback/clusters/{id}
(learning.view); POST .../suggest and .../candidate (prompts.edit). Everything a reader sees is limited to the
projects where their role holds learning.view."""
from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, not_found, require
from studio.learning import clusters, patterns
from studio.learning import library_service as svc
from studio.learning.perms import LEARNING_VIEW, PROMPTS_EDIT
from studio.learning.trace_routes import visible_projects

router = APIRouter(tags=["feedback"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]
PromptsEdit = Annotated[Auth, Depends(require(PROMPTS_EDIT, project_param=None))]


def _refused(e) -> JSONResponse:
    return JSONResponse({"detail": e.message, "error": e.code}, status_code=e.status)


def _visible_cluster(db, auth: Auth, cluster_id) -> set[uuid.UUID]:
    """The caller's visible projects; 404 when none of them has a flag in the cluster."""
    projects = visible_projects(db, auth, LEARNING_VIEW)
    if clusters.detail(db, cluster_id, projects) is None:
        raise not_found("Cluster not found.")
    return projects


@router.get("/feedback/clusters")
def list_clusters(auth: LearningView, db: DBDep) -> list[dict[str, Any]]:
    return clusters.list_clusters(db, visible_projects(db, auth, LEARNING_VIEW))


@router.get("/feedback/clusters/{cluster_id}")
def get_cluster(cluster_id: uuid.UUID, auth: LearningView, db: DBDep) -> dict[str, Any]:
    out = clusters.detail(db, cluster_id, visible_projects(db, auth, LEARNING_VIEW))
    if out is None:
        raise not_found("Cluster not found.")
    return out


@router.post("/feedback/clusters/{cluster_id}/suggest", status_code=202)
def suggest(cluster_id: uuid.UUID, auth: PromptsEdit, db: DBDep):
    projects = _visible_cluster(db, auth, cluster_id)
    try:
        job = patterns.suggest(db, auth.company_id, cluster_id, by=auth.user_id, projects=projects)
    except patterns.Refused as e:
        return _refused(e)
    return {"job_id": str(job.id)}


class CandidateIn(BaseModel):
    text: str | None = Field(default=None, max_length=20_000)
    why: str | None = Field(default=None, max_length=2000)


@router.post("/feedback/clusters/{cluster_id}/candidate", status_code=201)
def make_candidate(cluster_id: uuid.UUID, body: CandidateIn, auth: PromptsEdit, db: DBDep):
    projects = _visible_cluster(db, auth, cluster_id)
    try:
        v = patterns.candidate(db, auth.company_id, cluster_id, body=body.text, why=body.why, by=auth.user_id,
                               projects=projects)
    except (patterns.Refused, svc.Refused) as e:
        return _refused(e)
    return {"version_id": v.id, "label": v.label, "status": v.status, "source": v.source,
            "source_ref": v.source_ref}
