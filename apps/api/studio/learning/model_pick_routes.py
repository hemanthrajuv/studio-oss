# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model picks (learning-loop 7.2, API): the ranking per scenario and the suggestion for one shot."""
from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.learning import model_picks
from studio.learning.perms import LEARNING_VIEW

router = APIRouter(tags=["learning"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]


@router.get("/model-picks")
def ranking(auth: LearningView, db: DBDep, scenario: str = "general", kind: str = "image",
            project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Every model the workspace can see for the scenario, best first. With a project, models whose licence
    does not fit its intended use are listed as skipped with the reason."""
    if kind not in model_picks.KINDS:
        kind = "image"
    if project_id is not None:
        load_project(db, auth, project_id)
    return model_picks.rank(db, auth.company_id, scenario, kind=kind, project_id=project_id)


@router.get("/model-picks/for-shot/{shot_id}")
def for_shot(shot_id: uuid.UUID, auth: LearningView, db: DBDep, kind: str = "video") -> dict[str, Any]:
    from studio.preproduction.models import Shot
    shot = db.get(Shot, shot_id)
    if shot is None:
        raise not_found("Shot not found.")
    load_project(db, auth, shot.project_id)
    kind = kind if kind in model_picks.KINDS else "video"
    sc = model_picks.shot_scenario(db, shot, output="take" if kind == "video" else "keyframe")
    out = model_picks.rank(db, auth.company_id, sc.key if sc else "general", kind=kind, project_id=shot.project_id)
    best = next((m for m in out["models"] if m["model_id"] == out["suggested"]), None)
    return {"shot_id": str(shot.id), "scenario": out["scenario"], "suggested": best,
            "skipped_above": out["skipped_above"], "ranking_url": f"/models?scenario={out['scenario']['key']}"}
