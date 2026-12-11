# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which model does each generation step (model-settings spec).

A setting is `(company, project or none, step, band or none) → model`. Resolution for a project, most
specific first: project + band → project step → company + band → company step → refused ("choose a
model for this step"). A setting may only name a model that is in the catalogue, available to the
company, and offers the step's operation.
"""
from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.generation import catalog

BANDS = ("simple", "medium", "hard")

# step -> (kind, operations it can use, label)
STEPS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "keyframe_draft": ("image", ("image.generate", "image.edit"), "Keyframe draft"),
    "keyframe_final": ("image", ("image.generate", "image.edit"), "Keyframe final"),
    "image_edit": ("image", ("image.edit",), "Image edit"),
    "video_draft": ("video", ("video.i2v", "video.t2v"), "Video draft"),
    "video_final": ("video", ("video.i2v", "video.t2v"), "Video final"),
    "video_region_edit": ("video", ("video.edit", "video.region_edit"), "Video region edit"),
    "music": ("audio", ("audio.music",), "Music"),
    "voice": ("audio", ("audio.voice", "audio.tts", "audio.voice_design", "audio.voice_clone"), "Voice"),
}
KIND_WORD = {"image": "an image", "video": "a video", "audio": "an audio"}


class SettingRefused(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclasses.dataclass
class Resolved:
    step: str
    model_id: str
    params: dict[str, Any]
    source: str  # project_band | project | company_band | company
    band: str | None = None


def check_step(step: str, band: str | None = None) -> None:
    if step not in STEPS:
        raise SettingRefused("unknown_step", f"There is no step called {step!r}.")
    if band is not None and band not in BANDS:
        raise SettingRefused("unknown_band", f"Bands are {', '.join(BANDS)}; {band!r} is not one.")


def validate(db: DB, company_id, step: str, model_id: str, band: str | None = None) -> catalog.CatalogModel:
    """The catalogue entry for a model that may do this step, or SettingRefused with the reason."""
    check_step(step, band)
    cm = catalog.find(db, uuid.UUID(str(company_id)), model_id)
    if cm is None:
        raise SettingRefused("not_in_catalogue", f"{model_id} is not in the model catalogue.")
    if not cm.available:
        raise SettingRefused("unavailable", f"{model_id} is not available: {cm.reason}")
    kind, ops, label = STEPS[step]
    if cm.spec.kind != kind:
        raise SettingRefused("wrong_kind", f"{cm.spec.label} is {KIND_WORD.get(cm.spec.kind, cm.spec.kind)} model; "
                                           f"the {label.lower()} step needs {KIND_WORD[kind]} model.")
    if not set(cm.spec.operations) & set(ops):
        raise SettingRefused("wrong_operation", f"{cm.spec.label} does not offer {' or '.join(ops)}, "
                                                f"which the {label.lower()} step uses.")
    return cm


def rows(db: DB, company_id, project_id=None) -> list:
    from studio.generation.models import ModelSetting
    q = select(ModelSetting).where(ModelSetting.company_id == uuid.UUID(str(company_id)))
    q = q.where(ModelSetting.project_id.is_(None) if project_id is None
                else ModelSetting.project_id == uuid.UUID(str(project_id)))
    return list(db.scalars(q.order_by(ModelSetting.step, ModelSetting.band.nulls_first())))


def put(db: DB, company_id, project_id, step: str, band: str | None, model_id: str | None,
        params: dict | None, user_id) -> None:
    """Set (or, with model_id None, clear) one setting. Validates the model first."""
    from studio.generation.models import ModelSetting
    check_step(step, band)
    q = select(ModelSetting).where(ModelSetting.company_id == uuid.UUID(str(company_id)),
                                   ModelSetting.step == step,
                                   ModelSetting.band.is_(None) if band is None else ModelSetting.band == band,
                                   ModelSetting.project_id.is_(None) if project_id is None
                                   else ModelSetting.project_id == uuid.UUID(str(project_id)))
    row = db.scalar(q)
    if model_id is None:
        if row is not None:
            db.delete(row)
        return
    validate(db, company_id, step, model_id, band)
    if row is None:
        row = ModelSetting(company_id=uuid.UUID(str(company_id)),
                           project_id=uuid.UUID(str(project_id)) if project_id else None, step=step, band=band)
        db.add(row)
    row.model_id, row.params, row.updated_by = model_id, params or {}, user_id
    db.flush()


def resolve(db: DB, company_id, project_id, step: str, band: str | None = None) -> Resolved:
    """The model this project uses for a step (and band), or SettingRefused("no_model")."""
    check_step(step, band)
    project = rows(db, company_id, project_id) if project_id else []
    company = rows(db, company_id, None)
    order = []
    if band:
        order.append(("project_band", project, band))
    order.append(("project", project, None))
    if band:
        order.append(("company_band", company, band))
    order.append(("company", company, None))
    for source, candidates, b in order:
        for r in candidates:
            if r.step == step and r.band == b:
                return Resolved(step=step, model_id=r.model_id, params=dict(r.params or {}), source=source, band=b)
    raise SettingRefused("no_model", f"Choose a model for this step ({STEPS[step][2].lower()}) in Settings → Models.")


def try_resolve(db: DB, company_id, project_id, step: str, band: str | None = None) -> Resolved | None:
    try:
        return resolve(db, company_id, project_id, step, band)
    except SettingRefused:
        return None


def shot_suggestions(db: DB, company_id, project_id, step: str = "video_final") -> list[dict]:
    """Each shot's suggested video model from its complexity band, falling back to the step's model."""
    from studio.preproduction.models import Shot
    shots = db.scalars(select(Shot).where(Shot.project_id == uuid.UUID(str(project_id)),
                                          Shot.archived_at.is_(None)).order_by(Shot.position, Shot.code))
    out = []
    for s in shots:
        r = try_resolve(db, company_id, project_id, step, s.complexity_band)
        out.append({"shot_id": str(s.id), "code": s.code, "band": s.complexity_band,
                    "model_id": r.model_id if r else None, "source": r.source if r else None})
    return out
