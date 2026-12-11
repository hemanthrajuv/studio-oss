# SPDX-License-Identifier: AGPL-3.0-or-later
"""Region edit: fix one area or one stretch of seconds inside a take, where a model can (region-edit spec).

Models say what they can do with `ModelSpec.region_edit = {mask, time_range, max_range_s}`. The tool is
offered from the project's `video_region_edit` model: `availability` names why it is not (no model set,
the model cannot edit an area or a time range, or no model here can edit part of a clip at all).

`quote_region` quotes one `video.region_edit` run: the source clip as reference `source_video`, the mask
picture (a PNG the web draws on a frame, uploaded as media) as the request's mask, and `t0`/`t1` in the
request params. On acceptance a take is written (relation `region_edit`, parent the source take) with the
mask, range and instruction in `ops.region`; the source take is never touched. The run is a `gen.run`
job whose target is that take (the design's `gen.region_edit`).
"""
from __future__ import annotations

import random
import uuid
from typing import Any

from sqlalchemy.orm import Session as DB

from studio.db.models import Asset
from studio.generation import catalog, model_settings, quotes
from studio.generation.models import Quote
from studio.generation.providers.contract import GenRequest, Reference
from studio.projects.errors import ApiError
from studio.takes import video
from studio.takes.models import Take

PURPOSE = "take_region_edit"
STEP = "video_region_edit"
NONE_CAN = "no model here can edit part of a clip"
# lineage the region-edit take carries from its source take
INHERITED = ("tier", "keyframe_id", "motion_prompt_typed", "motion_prompt_sent", "prompt_parts", "chips",
             "references", "prompt_version_id")
WHAT = {"mask": "an area", "time_range": "a time range"}


def refused(code: str, detail: str, status: int = 409, **extra: Any) -> ApiError:
    return ApiError(status, code, detail, **extra)


def _capable(db: DB, company_id, kinds: list[str]) -> list[catalog.CatalogModel]:
    return [cm for cm in catalog.for_company(db, company_id)
            if cm.available and cm.spec.kind == "video" and cm.spec.region_edit
            and all(cm.spec.region_edit.get(k) for k in kinds)]


def availability(db: DB, company_id, project_id, kinds: list[str] | None = None) -> dict[str, Any]:
    """Whether region edit is offered for `kinds` (mask, time_range; any when None), and why not."""
    kinds = kinds or []
    res = model_settings.try_resolve(db, company_id, project_id, STEP)
    capable = _capable(db, company_id, kinds)
    out: dict[str, Any] = {"available": False, "reason": None, "model_id": None, "flags": None,
                           "capable_models": [cm.spec.model_id for cm in capable]}
    if res is None:
        out["reason"] = (NONE_CAN.capitalize() + "." if not capable else
                         "Choose a model for the video region edit step in Settings → Models: "
                         + ", ".join(cm.spec.label for cm in capable) + " can do it.")
        return out
    cm = catalog.find(db, uuid.UUID(str(company_id)), res.model_id)
    out["model_id"] = res.model_id
    if cm is None or not cm.available:
        out["reason"] = f"{res.model_id} is not available: {cm.reason if cm else 'not in the catalogue'}."
        return out
    flags = cm.spec.region_edit or {}
    out["flags"] = flags or None
    lacking = [k for k in (kinds or ["mask", "time_range"]) if not flags.get(k)]
    if not flags or (kinds and lacking):
        if not capable:
            out["reason"] = NONE_CAN.capitalize() + "."
        else:
            what = " or ".join(WHAT[k] for k in lacking) if kinds else "part of a clip"
            out["reason"] = (f"{cm.spec.label} cannot edit {what}; " + ", ".join(c.spec.label for c in capable)
                             + " can: choose it for the video region edit step.")
        return out
    out["available"], out["params"] = True, res.params
    return out


def quote_region(db: DB, auth, project, shot, take: Take, *, instruction: str, mask_media_id: uuid.UUID | None,
                 t0: float | None, t1: float | None, via: str = "app") -> Quote:
    instruction = (instruction or "").strip()
    if not instruction:
        raise refused("invalid", "Say what the fix is.", 422)
    if take.state != "ready" or take.media_id is None:
        raise refused("take_not_ready", f"Take {take.n}{take.slot or ''} has no finished clip yet.")
    if (t0 is None) != (t1 is None):
        raise refused("invalid", "A time range needs both a start and an end.", 422)
    kinds = (["mask"] if mask_media_id else []) + (["time_range"] if t0 is not None else [])
    if not kinds:
        raise refused("invalid", "Mark an area on a frame or a time range on the take.", 422)
    avail = availability(db, auth.company_id, project.id, kinds)
    if not avail["available"]:
        raise refused("region_edit_unavailable", avail["reason"], capable_models=avail["capable_models"])
    flags = avail["flags"] or {}
    dur = float(take.duration_s) if take.duration_s is not None else None
    if t0 is not None:
        if t0 < 0 or t1 <= t0 or (dur is not None and t1 > dur + 1e-6):
            raise refused("invalid", f"The range must lie within the take (0–{dur:g} s) and end after it starts."
                          if dur is not None else "The range must end after it starts.", 422)
        mx = flags.get("max_range_s")
        if mx and t1 - t0 > float(mx) + 1e-6:
            raise refused("invalid", f"This model edits at most {float(mx):g} s at a time.", 422)
    mask_ref = None
    if mask_media_id is not None:
        m = db.get(Asset, mask_media_id)
        if m is None or m.project_id != project.id or not (m.content_type or "").startswith("image/"):
            raise refused("invalid", "The mask must be a picture uploaded to this project.", 422)
        mask_ref = {"media_id": str(m.id), "sha256": m.sha256, "content_type": m.content_type}
    src = db.get(Asset, take.media_id)
    model_id, params = avail["model_id"], dict(avail.get("params") or {})
    cm = catalog.find(db, auth.company_id, model_id)
    seed = random.SystemRandom().randrange(1, 2**31 - 1) if cm.spec.supports_seed else None
    region = {"instruction": instruction, "mask_media_id": str(mask_media_id) if mask_media_id else None,
              "t0": t0, "t1": t1}
    req = GenRequest(model_id=model_id, operation="video.region_edit", prompt=instruction,
                     references=[Reference(name="source", role="source_video", media_id=str(take.media_id),
                                           sha256=src.sha256 if src else None, content_type="video/mp4")],
                     mask=Reference(name="mask", role="mask", media_id=mask_ref["media_id"],
                                    sha256=mask_ref["sha256"], content_type=mask_ref["content_type"])
                     if mask_ref else None,
                     seed=seed, width=take.width, height=take.height,
                     params={**params, **({"t0": t0, "t1": t1} if t0 is not None else {})})
    spec = {"pair_id": None, "shot_id": str(take.shot_id), "slot": None, "relation": "region_edit",
            "parent_take_id": str(take.id), "model_id": model_id, "provider_id": cm.provider_id, "seed": seed,
            "settings": {"source_take_id": str(take.id), "region": region},
            "ops": {"op": "region_edit", "region": region, "source_take_id": str(take.id)},
            **{k: (str(getattr(take, k)) if isinstance(getattr(take, k), uuid.UUID) else getattr(take, k))
               for k in INHERITED}}
    try:
        return quotes.create(db, auth, project.id, purpose=PURPOSE,
                             runs=[quotes.RunSpec(req, {"kind": "take", "take": spec}, label="region edit")],
                             context={"shot_id": str(shot.id), "take_id": str(take.id), "kind": "region_edit"},
                             via=via)
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None


def register() -> None:
    quotes.ACCEPT_HOOKS[PURPOSE] = video.on_accept


register()
