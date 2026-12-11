# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rubrics (learning-loop 6.1, 6.5): GET /rubrics, GET /rubrics/{key} (learning.view): library versions
(read-only) and the company's own, the live one marked, criteria new since the version before, and judge
agreement; POST /rubrics/{key}/versions and POST /rubrics/{key}/versions/{id}/activate (evals.manage)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from studio import library
from studio.deps import Auth, DBDep, require
from studio.learning import evals
from studio.learning.perms import EVALS_MANAGE, LEARNING_VIEW

router = APIRouter(tags=["evals"])
LearningView = Annotated[Auth, Depends(require(LEARNING_VIEW, project_param=None))]
EvalsManage = Annotated[Auth, Depends(require(EVALS_MANAGE, project_param=None))]


def refused(e: evals.Refused) -> JSONResponse:
    return JSONResponse({"detail": e.message, "error": e.code}, status_code=e.status)


def _version_out(v: evals.RubricVersion, before: evals.RubricVersion | None) -> dict[str, Any]:
    new = set(evals.new_keys(v, before))
    return {"id": v.id, "label": v.label, "origin": v.origin, "status": v.status, "read_only": v.origin == "library",
            "pass_threshold": v.pass_threshold, "why": v.why, "created_at": v.created_at,
            "base_version_id": v.base_version_id,
            "criteria": [{**c, "new": c["key"] in new} for c in v.criteria]}


@router.get("/rubrics")
def list_rubrics(auth: LearningView, db: DBDep) -> list[dict[str, Any]]:
    lib = library.current()
    out = []
    for key, r in sorted(lib.rubrics.items()):
        lv = evals.live(db, key)
        out.append({"key": key, "title": r.title, "applies_to": list(r.applies_to),
                    "live": {"id": lv.id, "label": lv.label, "origin": lv.origin},
                    "agreement": evals.agreement(db, key)})
    return out


@router.get("/rubrics/{key}")
def get_rubric(key: str, auth: LearningView, db: DBDep):
    try:
        vs = evals.versions(db, key)
    except evals.Refused as e:
        return refused(e)
    r = library.current().rubric(key)
    asc = list(reversed(vs))
    outs = [_version_out(v, asc[i - 1] if i else None) for i, v in enumerate(asc)]
    return {"key": key, "title": r.title, "applies_to": list(r.applies_to), "versions": list(reversed(outs)),
            "agreement": evals.agreement(db, key)}


class Criterion(BaseModel):
    key: str = Field(max_length=80)
    name: str | None = Field(default=None, max_length=120)
    how: str = Field(max_length=2000)
    weight: float
    critical: bool = False


class VersionIn(BaseModel):
    criteria: list[Criterion] = Field(max_length=evals.MAX_CRITERIA)
    pass_threshold: float
    why: str = Field(default="", max_length=2000)
    base_version_id: str | None = None


@router.post("/rubrics/{key}/versions", status_code=201)
def new_version(key: str, body: VersionIn, auth: EvalsManage, db: DBDep):
    try:
        v = evals.create_version(db, auth.company_id, key, [c.model_dump() for c in body.criteria],
                                 body.pass_threshold, body.why, base_version_id=body.base_version_id, by=auth.user_id)
        before = evals.find(db, key, v.base_version_id) if v.base_version_id else None
    except evals.Refused as e:
        return refused(e)
    return _version_out(v, before)


@router.post("/rubrics/{key}/versions/{version_id}/activate")
def activate(key: str, version_id: str, auth: EvalsManage, db: DBDep):
    try:
        v = evals.activate(db, auth.company_id, key, version_id, by=auth.user_id)
    except evals.Refused as e:
        return refused(e)
    return _version_out(v, None)


# --- eval sets and cases (6.2) --------------------------------------------------------------------------

from studio.learning import evalruns  # noqa: E402
from studio.learning.perms import EVALS_RUN  # noqa: E402

EvalsRun = Annotated[Auth, Depends(require(EVALS_RUN, project_param=None))]


# Reading sets needs evals.run (a producer picks one to run); writing them needs evals.manage.
@router.get("/eval-sets")
def list_sets(auth: EvalsRun, db: DBDep) -> list[dict[str, Any]]:
    return evalruns.list_sets(db, _visible(db, auth))


@router.get("/eval-sets/{set_ref}")
def get_set(set_ref: str, auth: EvalsRun, db: DBDep):
    try:
        return evalruns.get_set(db, set_ref, _visible(db, auth))
    except evals.Refused as e:
        return refused(e)


class SetIn(BaseModel):
    name: str = Field(max_length=200)
    prompt_key: str | None = None
    rubric_key: str | None = None


@router.post("/eval-sets", status_code=201)
def create_set(body: SetIn, auth: EvalsManage, db: DBDep):
    try:
        return evalruns.create_set(db, auth.company_id, body.name, body.prompt_key, body.rubric_key, by=auth.user_id)
    except evals.Refused as e:
        return refused(e)


class CaseIn(BaseModel):
    """Either an output to save (`from_kind`, `from_id`) or the inputs themselves."""
    from_kind: str | None = None
    from_id: str | None = None
    variables: dict[str, Any] | None = None
    inputs: dict[str, Any] | None = None
    human_verdict: str | None = None


@router.post("/eval-sets/{set_ref}/cases", status_code=201)
def add_case(set_ref: str, body: CaseIn, auth: EvalsManage, db: DBDep):
    try:
        if body.from_kind and body.from_id:
            from studio.review import subjects
            s = subjects.get(db, auth, body.from_kind, body.from_id)
            return evalruns.case_from_output(db, auth.company_id, set_ref, s, variables=body.variables,
                                             by=auth.user_id)
        inputs = dict(body.inputs or {})
        if body.variables is not None:
            inputs["variables"] = body.variables
        return evalruns.add_case(db, auth.company_id, set_ref, inputs, body.human_verdict, by=auth.user_id)
    except evals.Refused as e:
        return refused(e)


# --- quotes and runs (6.3, 6.4) -------------------------------------------------------------------------

class QuoteIn(BaseModel):
    prompt_key: str
    candidate_version_id: str | None = None  # a compare run: this candidate against the live version
    variants: list[dict[str, Any]] | None = None  # a variants run (evals-and-arena): [{prompt_version_id|version,
    #   model, key}], quoted by evalruns.VARIANT_QUOTE[0]
    eval_set: str
    project_id: str
    rubric_version_id: str | None = None
    model_id: str | None = None
    params: dict[str, Any] | None = None   # the model's generation parameters


@router.post("/evals/quote", status_code=201)
def eval_quote(body: QuoteIn, auth: EvalsRun, db: DBDep):
    import uuid as _uuid

    from studio.deps import load_project, not_found
    try:
        project = load_project(db, auth, _uuid.UUID(body.project_id))
    except ValueError:
        raise not_found("Project not found.") from None
    try:
        if body.variants:
            if not evalruns.VARIANT_QUOTE:
                raise evals.Refused("variants_unavailable", "Variant runs are not available on this server.", 422)
            return evalruns.VARIANT_QUOTE[0](db, auth, prompt_key=body.prompt_key, set_ref=body.eval_set,
                                             project_id=project.id, variants=body.variants,
                                             rubric_version_id=body.rubric_version_id, params=body.params)
        if not body.candidate_version_id:
            raise evals.Refused("candidate_required", "Pick the candidate version to compare with the live one.", 422)
        return evalruns.quote(db, auth, prompt_key=body.prompt_key, candidate_version_id=body.candidate_version_id,
                              set_ref=body.eval_set, project_id=project.id,
                              rubric_version_id=body.rubric_version_id, model_id=body.model_id,
                              params=body.params)
    except evals.Refused as e:
        return refused(e)


class EvalRunIn(BaseModel):
    quote_id: str


@router.post("/evals/runs", status_code=201)
def start_run(body: EvalRunIn, auth: EvalsRun, db: DBDep):
    import uuid as _uuid
    try:
        return evalruns.start(db, auth, _uuid.UUID(body.quote_id))
    except ValueError:
        return refused(evals.Refused("not_found", "No such eval quote.", 404))
    except evals.Refused as e:
        return refused(e)


def _visible(db, auth):
    from studio.learning.perms import LEARNING_VIEW as _LV
    from studio.learning.trace_routes import visible_projects
    return visible_projects(db, auth, _LV)


@router.get("/evals/runs")
def list_runs(auth: LearningView, db: DBDep, prompt_key: str | None = None) -> list[dict[str, Any]]:
    """Eval runs on projects the caller may see (learning.view on the project)."""
    return evalruns.list_runs(db, _visible(db, auth), prompt_key)


@router.get("/evals/runs/{run_id}")
def get_run(run_id: str, auth: LearningView, db: DBDep):
    import uuid as _uuid

    from studio.deps import not_found
    try:
        out = evalruns.run_out(db, _uuid.UUID(run_id))
    except ValueError:
        out = None
    if out is None or evalruns.project_of(db, _uuid.UUID(run_id)) not in _visible(db, auth):
        raise not_found("Eval run not found.")
    return out
