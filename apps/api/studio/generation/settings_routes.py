# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model catalogue, licence facts, model settings, project usage and credits (model-settings and
model-licences specs). Workspace settings are not project content and write no activity; the project
routes record what changed in the project's activity log."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from studio.deps import AuthDep, Auth, DBDep, load_project, not_found, require
from studio.generation import catalog, licences, model_settings, perms
from studio.generation.models import ModelLicence, ProjectUsage
from studio.projects import activity

router = APIRouter(tags=["models"])

ModelsManage = Annotated[Auth, Depends(require(perms.MODELS_MANAGE, project_param=None))]
View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("projects.edit"))]


def _refused(e: model_settings.SettingRefused) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"error": e.code, "message": e.message})


def _member(auth: Auth) -> uuid.UUID:
    if auth.company_id is None:
        raise not_found("No workspace.")
    return auth.company_id


# --- catalogue and licences ----------------------------------------------------------------------

class LicenceOut(BaseModel):
    summary: str
    commercial_use: bool | None = None
    research_only: bool | None = None
    barred_territories: list[str] = []
    credit_line: str | None = None
    source_url: str | None = None
    checked_at: dt.date | None = None
    note: str | None = None
    source: str = "none"


class ModelOut(BaseModel):
    model_id: str
    label: str
    kind: str
    operations: list[str]
    provider_id: str
    provider_label: str
    available: bool
    reason: str | None = None
    max_refs: int
    supports_seed: bool
    price_basis: str
    notes: str = ""
    steps: list[str] = []
    licence: LicenceOut


def _licence_out(f: licences.Facts) -> LicenceOut:
    return LicenceOut(summary=f.summary(), commercial_use=f.commercial_use, research_only=f.research_only,
                      barred_territories=list(f.barred_territories or []), credit_line=f.credit_line,
                      source_url=f.source_url, checked_at=f.checked_at, note=f.note, source=f.source)


def _steps_for(cm: catalog.CatalogModel) -> list[str]:
    return [s for s, (kind, ops, _) in model_settings.STEPS.items()
            if cm.spec.kind == kind and set(cm.spec.operations) & set(ops)]


def _model_out(cm: catalog.CatalogModel, f: licences.Facts) -> ModelOut:
    s = cm.spec
    return ModelOut(model_id=s.model_id, label=s.label, kind=s.kind, operations=list(s.operations),
                    provider_id=cm.provider_id, provider_label=cm.provider_label, available=cm.available,
                    reason=cm.reason, max_refs=s.max_refs, supports_seed=s.supports_seed,
                    price_basis=s.price_basis, notes=s.notes or "", steps=_steps_for(cm), licence=_licence_out(f))


@router.get("/models", response_model=list[ModelOut])
def list_models(auth: AuthDep, db: DBDep) -> list[ModelOut]:
    """Every model the installed providers offer, with availability (and why not) and licence facts."""
    company = _member(auth)
    models = catalog.for_company(db, company)
    facts = licences.all_facts(db, company, [m.spec.model_id for m in models])
    return [_model_out(m, facts[m.spec.model_id]) for m in models]


class LicenceIn(BaseModel):
    commercial_use: bool | None = None
    research_only: bool | None = None
    barred_territories: list[str] | None = None
    credit_line: str | None = Field(None, max_length=500)
    source_url: str | None = Field(None, max_length=2000)
    checked_at: dt.date | None = None

    @field_validator("barred_territories")
    @classmethod
    def _codes(cls, v):
        return None if v is None else sorted({t.strip().upper() for t in v if t and t.strip()})

    @field_validator("source_url")
    @classmethod
    def _url(cls, v):
        if v and not v.startswith(("https://", "http://")):
            raise ValueError("The source link must be an http(s) address.")
        return v


@router.patch("/models/{model_id}/licence", response_model=ModelOut)
def edit_licence(model_id: str, body: LicenceIn, auth: ModelsManage, db: DBDep) -> ModelOut:
    """Record the company's licence facts for a model; the check date defaults to today."""
    company = _member(auth)
    cm = catalog.find(db, company, model_id)
    if cm is None:
        raise not_found("No such model in the catalogue.")
    row = db.get(ModelLicence, (company, model_id)) or ModelLicence(company_id=company, model_id=model_id)
    db.add(row)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    if "checked_at" not in body.model_fields_set:
        row.checked_at = dt.date.today()
    row.updated_by, row.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    db.flush()
    return _model_out(cm, licences.facts(db, company, model_id))


# --- model settings ----------------------------------------------------------------------------

class SettingIn(BaseModel):
    step: str
    band: Literal["simple", "medium", "hard"] | None = None
    model_id: str | None = None  # null clears the setting
    params: dict[str, Any] = {}


class SettingOut(BaseModel):
    step: str
    band: str | None = None
    model_id: str
    params: dict[str, Any] = {}
    level: str


class StepOut(BaseModel):
    step: str
    label: str
    kind: str
    model_id: str | None = None
    source: str | None = None
    message: str | None = None  # why nothing resolves
    warnings: list[dict] = []


class SettingsOut(BaseModel):
    settings: list[SettingOut]
    steps: list[StepOut]


def _settings_out(db, company, project_id=None) -> SettingsOut:
    level = "project" if project_id else "company"
    settings = [SettingOut(step=r.step, band=r.band, model_id=r.model_id, params=r.params or {}, level=level)
                for r in model_settings.rows(db, company, project_id)]
    steps = []
    for step, (kind, _, label) in model_settings.STEPS.items():
        try:
            r = model_settings.resolve(db, company, project_id, step)
            warns = [w.as_dict() for w in licences.warnings_for(db, company, project_id, r.model_id)] \
                if project_id else []
            steps.append(StepOut(step=step, label=label, kind=kind, model_id=r.model_id, source=r.source,
                                 warnings=warns))
        except model_settings.SettingRefused as e:
            steps.append(StepOut(step=step, label=label, kind=kind, message=e.message))
    return SettingsOut(settings=settings, steps=steps)


@router.get("/settings/models", response_model=SettingsOut)
def company_settings(auth: AuthDep, db: DBDep) -> SettingsOut:
    return _settings_out(db, _member(auth))


@router.put("/settings/models", response_model=SettingsOut)
def put_company_setting(body: SettingIn, auth: ModelsManage, db: DBDep) -> SettingsOut:
    """Set or clear the company's model for a step (optionally for one complexity band)."""
    company = _member(auth)
    try:
        model_settings.put(db, company, None, body.step, body.band, body.model_id, body.params, auth.user_id)
    except model_settings.SettingRefused as e:
        raise _refused(e) from e
    return _settings_out(db, company)


@router.get("/projects/{project_id}/settings/models", response_model=SettingsOut)
def project_settings(project_id: uuid.UUID, auth: View, db: DBDep) -> SettingsOut:
    project = load_project(db, auth, project_id)
    return _settings_out(db, project.company_id, project.id)


@router.put("/projects/{project_id}/settings/models", response_model=SettingsOut)
@activity.logged
def put_project_setting(project_id: uuid.UUID, body: SettingIn, auth: Edit, db: DBDep) -> SettingsOut:
    """Override (or with model_id null, stop overriding) the company's model for a step in this project."""
    project = load_project(db, auth, project_id)
    try:
        model_settings.put(db, project.company_id, project.id, body.step, body.band, body.model_id, body.params,
                           auth.user_id)
    except model_settings.SettingRefused as e:
        raise _refused(e) from e
    label = model_settings.STEPS[body.step][2].lower() + (f" ({body.band} shots)" if body.band else "")
    summary = (f"set the {label} model to {body.model_id}" if body.model_id
               else f"went back to the workspace's {label} model")
    activity.record(db, auth, project.id, "changed", "project", project.id, summary,
                    {"step": body.step, "band": body.band, "model_id": body.model_id})
    return _settings_out(db, project.company_id, project.id)


class Suggestion(BaseModel):
    shot_id: str
    code: str
    band: str | None = None
    model_id: str | None = None
    source: str | None = None


@router.get("/projects/{project_id}/shots/model-suggestions", response_model=list[Suggestion])
def shot_model_suggestions(project_id: uuid.UUID, auth: View, db: DBDep,
                           step: Literal["video_draft", "video_final"] = "video_final") -> list[Suggestion]:
    """The shot list's suggested video model for each shot: its band's model, else the step's model."""
    from studio.people import shares
    from studio.preproduction.registrations import SHOT
    project = load_project(db, auth, project_id)
    rows = model_settings.shot_suggestions(db, project.company_id, project.id, step)
    seen = {str(i) for i in shares.visible(db, auth, project.id, SHOT, [uuid.UUID(r["shot_id"]) for r in rows])}
    return [Suggestion(**r) for r in rows if r["shot_id"] in seen]  # a client sees only shots shared with them


# --- project usage and credits -------------------------------------------------------------------

class UsageIO(BaseModel):
    intended_use: Literal["private", "commercial", "client"] = "private"
    territories: list[str] = []

    @field_validator("territories")
    @classmethod
    def _codes(cls, v):
        return sorted({t.strip().upper() for t in v if t and t.strip()})


@router.get("/projects/{project_id}/usage", response_model=UsageIO)
def get_usage(project_id: uuid.UUID, auth: View, db: DBDep) -> UsageIO:
    project = load_project(db, auth, project_id)
    use, territories = licences.project_usage(db, project.id)
    return UsageIO(intended_use=use, territories=territories)


@router.put("/projects/{project_id}/usage", response_model=UsageIO)
@activity.logged
def put_usage(project_id: uuid.UUID, body: UsageIO, auth: Edit, db: DBDep) -> UsageIO:
    """Record what the project is for (private, commercial, client) and where it will be released."""
    project = load_project(db, auth, project_id)
    row = db.get(ProjectUsage, project.id) or ProjectUsage(project_id=project.id, company_id=project.company_id)
    db.add(row)
    row.intended_use, row.territories = body.intended_use, body.territories
    row.updated_by, row.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    where = f", released in {', '.join(body.territories)}" if body.territories else ""
    activity.record(db, auth, project.id, "changed", "project", project.id,
                    f"set the intended use to {body.intended_use}{where}", body.model_dump())
    return body


class CreditOut(BaseModel):
    model_id: str
    credit_line: str


@router.get("/projects/{project_id}/credits", response_model=list[CreditOut])
def project_credits(project_id: uuid.UUID, auth: View, db: DBDep) -> list[CreditOut]:
    """Credit lines required by every model used in this project's finished outputs."""
    project = load_project(db, auth, project_id)
    return [CreditOut(**c) for c in licences.credits(db, project.company_id, project.id)]
