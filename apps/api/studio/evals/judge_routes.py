# SPDX-License-Identifier: AGPL-3.0-or-later
"""Judges, blind label tasks and the calibration bar (evals-and-arena 4.1-4.3).

The judge registry and calibration figures carry no outputs, inputs or verdicts, so they are company-wide.
Label items show outputs and inputs, so every label route is limited to projects where the caller holds
`evals.label` (visible_projects); items elsewhere are skipped by /next and 404 on submit."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from studio.deps import Auth, DBDep, require
from studio.evals import calibration, judges, labels
from studio.evals.perms import EVALS_LABEL
from studio.evals.routes import refused
from studio.learning import evals
from studio.learning.perms import EVALS_MANAGE, LEARNING_VIEW

router = APIRouter(tags=["evals"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]
EvalsManage = Annotated[Auth, Depends(require(EVALS_MANAGE, project_param=None))]
EvalsLabel = Annotated[Auth, Depends(require(EVALS_LABEL, project_param=None))]


def label_projects(db, auth) -> set:
    from studio.learning.trace_routes import visible_projects
    return visible_projects(db, auth, EVALS_LABEL)


@router.get("/judges")
def list_judges(db: DBDep, auth: LearningView):
    return judges.list_judges(db)


@router.get("/judges/{ref}")
def get_judge(ref: str, db: DBDep, auth: LearningView):
    try:
        j = judges.out(db, judges.resolve(db, ref))
    except evals.Refused as e:
        return refused(e)
    tasks = db.execute(text("select id, n, status, created_at from label_tasks where judge_ref = :r "
                            "order by created_at desc limit 20"), {"r": ref}).mappings().all()
    return {**j, "history": judges.history(db, ref),
            "label_tasks": [{"id": str(t["id"]), "n": t["n"], "status": t["status"],
                             "created_at": t["created_at"].isoformat()} for t in tasks]}


class LabelTaskIn(BaseModel):
    n: int = Field(default=labels.DEFAULT_N, ge=2, le=labels.MAX_N)
    project_ids: list[str] = Field(default_factory=list, max_length=50)


@router.post("/judges/{ref}/label-tasks", status_code=201)
def create_label_task(ref: str, body: LabelTaskIn, db: DBDep, auth: EvalsManage):
    from studio.learning.trace_routes import visible_projects
    seen = visible_projects(db, auth, LEARNING_VIEW)
    wanted = [p for p in body.project_ids if any(str(v) == p for v in seen)] or [str(p) for p in seen]
    if not wanted:
        return refused(evals.Refused("no_projects", "You can see no project to sample outputs from.", 403))
    try:
        return labels.create_task(db, auth, ref, n=body.n, project_ids=wanted)
    except evals.Refused as e:
        return refused(e)


@router.get("/label-tasks/{task_id}")
def get_label_task(task_id: str, db: DBDep, auth: EvalsLabel):
    try:
        return labels.task_out(db, task_id, auth, label_projects(db, auth))
    except evals.Refused as e:
        return refused(e)


@router.get("/label-tasks/{task_id}/next")
def next_label_item(task_id: str, db: DBDep, auth: EvalsLabel):
    try:
        item = labels.next_item(db, auth, task_id, label_projects(db, auth))
    except evals.Refused as e:
        return refused(e)
    return item if item is not None else Response(status_code=204)


class LabelIn(BaseModel):
    criteria: dict[str, bool] = Field(default_factory=dict)
    overall: bool
    note: str = Field(default="", max_length=2000)
    seconds: int | None = Field(default=None, ge=0, le=86400)


@router.post("/label-tasks/{task_id}/items/{item_id}/label", status_code=201)
def label_item(task_id: str, item_id: str, body: LabelIn, db: DBDep, auth: EvalsLabel):
    try:
        return labels.submit(db, auth, task_id, item_id, label_projects(db, auth), criteria=body.criteria,
                             overall=body.overall, note=body.note, seconds=body.seconds)
    except evals.Refused as e:
        return refused(e)


class EvalSettingsIn(BaseModel):
    kappa_min: float = Field(ge=0, le=1)
    false_pass_max: float = Field(ge=0, le=1)
    min_labels: int = Field(ge=1, le=10000)
    arena_min_votes: int = Field(ge=1, le=100000)
    arena_min_voters: int = Field(ge=1, le=1000)


@router.get("/eval-settings")
def get_settings(db: DBDep, auth: EvalsManage):
    return calibration.settings(db)


@router.put("/eval-settings")
def put_settings(body: EvalSettingsIn, db: DBDep, auth: EvalsManage):
    db.execute(text(
        "insert into eval_settings (company_id, kappa_min, false_pass_max, min_labels, arena_min_votes, "
        "arena_min_voters, updated_by, updated_at) values (:c, :k, :f, :m, :v, :vv, :u, now()) "
        "on conflict (company_id) do update set kappa_min = excluded.kappa_min, false_pass_max = "
        "excluded.false_pass_max, min_labels = excluded.min_labels, arena_min_votes = excluded.arena_min_votes, "
        "arena_min_voters = excluded.arena_min_voters, updated_by = excluded.updated_by, updated_at = now()"),
        {"c": str(auth.company_id), "k": body.kappa_min, "f": body.false_pass_max, "m": body.min_labels,
         "v": body.arena_min_votes, "vv": body.arena_min_voters, "u": auth.user_id})
    return calibration.settings(db)


__all__ = ["router", "JSONResponse"]
