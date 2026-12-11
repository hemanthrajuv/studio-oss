# SPDX-License-Identifier: AGPL-3.0-or-later
"""Batch edit: one instruction applied to several keyframes, each as its own traced edit (batch-edit spec).

`quote_batch` stores a `batch_edits` row and one quote with one `image.edit` run per keyframe (the design's
`gen.edit` jobs are `gen.run` jobs whose target is a keyframe, so the job monitor's retry re-quotes them).
Each run sends the original picture as its source and the wording

    Change only: {instruction}. Keep everything else exactly as in the source image: people, faces,
    outfits, framing and light.

On acceptance each edit is written as a new keyframe (relation `edit`, parent the original, `batch_edit_id`
set) by generation-core's keyframe hook; the original is never touched. Items succeed or fail on their own
(one job each); a failed item keeps the provider's words and is retried alone with `quote_retry`, which
quotes that one image from the edit's own lineage. "Edit instead of re-render" is a batch of one.
"""
from __future__ import annotations

import random
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset
from studio.generation import keyframes, model_settings, quotes
from studio.generation.models import Keyframe, Quote
from studio.generation.providers.contract import GenRequest, Reference
from studio.projects.errors import ApiError
from studio.takes.models import BatchEdit

PURPOSE = "batch_edit"
STEP = "image_edit"
MAX_ITEMS = 50
WORDING = ("Change only: {instruction}. Keep everything else exactly as in the source image: people, faces, "
           "outfits, framing and light.")


def refused(code: str, detail: str, status: int = 409, **extra: Any) -> ApiError:
    return ApiError(status, code, detail, **extra)


def visible_ids(db: DB, auth, project_id, ks: list[Keyframe]) -> set[uuid.UUID]:
    """The keyframes the caller may see: a client (guest) sees only keyframes of shots shared with them,
    and no keyframe outside a shot (lock tests); everyone else with the project sees all."""
    from studio.people import shares
    from studio.preproduction.shots import SHOT
    shots = shares.visible(db, auth, project_id, SHOT, {k.shot_id for k in ks if k.shot_id})
    guest = shares.is_guest(shares._effective_role(db, auth, project_id))
    return {k.id for k in ks if (k.shot_id in shots if k.shot_id else not guest)}


def wording(instruction: str) -> str:
    return WORDING.format(instruction=instruction.strip().rstrip("."))


def _model(db: DB, auth, project_id, model_id: str | None):
    try:
        if model_id:
            params: dict[str, Any] = {}
        else:
            res = model_settings.resolve(db, auth.company_id, project_id, STEP)
            model_id, params = res.model_id, res.params
        cm = model_settings.validate(db, auth.company_id, STEP, model_id)
    except model_settings.SettingRefused as e:
        raise refused(e.code, e.message) from None
    if "image.edit" not in cm.spec.operations:
        raise refused("wrong_operation", f"{cm.spec.label} does not offer image edits.")
    return model_id, params, cm


def _source_ref(db: DB, k: Keyframe) -> dict[str, Any]:
    a = db.get(Asset, k.media_id)
    return {"media_id": str(k.media_id), "sha256": a.sha256 if a else None, "role": "source",
            "content_type": a.content_type if a else "image/png", "source": "keyframe", "keyframe_id": str(k.id),
            "note": f"original keyframe v{k.n}"}


def _request(model_id: str, prompt: str, ref: dict[str, Any], seed: int | None, settings: dict[str, Any],
             params: dict[str, Any]) -> GenRequest:
    return GenRequest(model_id=model_id, operation="image.edit", prompt=prompt,
                      references=[Reference(name="source", role="source", media_id=ref["media_id"],
                                            sha256=ref.get("sha256"),
                                            content_type=ref.get("content_type") or "image/png")],
                      seed=seed, width=settings.get("width"), height=settings.get("height"), params=params)


def quote_batch(db: DB, auth, project, keyframe_ids: list[uuid.UUID], instruction: str, *,
                model_id: str | None = None, via: str = "app") -> tuple[Quote, BatchEdit]:
    instruction = (instruction or "").strip()
    if not instruction:
        raise refused("invalid", "Say what to change.", 422)
    if len(instruction) > 2000:
        raise refused("invalid", "Keep the instruction under 2000 characters.", 422)
    ids = list(dict.fromkeys(keyframe_ids))
    if not ids:
        raise refused("invalid", "Select at least one keyframe.", 422)
    if len(ids) > MAX_ITEMS:
        raise refused("invalid", f"Edit at most {MAX_ITEMS} keyframes at once.", 422)
    found = {k.id: k for k in db.scalars(select(Keyframe).where(Keyframe.id.in_(ids),
                                                                 Keyframe.project_id == project.id))}
    seen = visible_ids(db, auth, project.id, list(found.values()))
    found = {i: k for i, k in found.items() if i in seen}
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise refused("not_found", "Some selected keyframes are not in this project.", 404, missing=missing)
    not_ready = [found[i] for i in ids if found[i].state != "ready" or found[i].media_id is None]
    if not_ready:
        raise refused("keyframe_not_ready", "Only finished keyframes can be edited: "
                      + ", ".join(f"v{k.n}" for k in not_ready) + " have no picture yet.",
                      keyframe_ids=[str(k.id) for k in not_ready])
    model_id, params, cm = _model(db, auth, project.id, model_id)
    sent = wording(instruction)
    batch = BatchEdit(company_id=auth.company_id, project_id=project.id, instruction=instruction,
                      model_id=model_id, item_count=len(ids), created_by=auth.user_id)
    db.add(batch)
    db.flush()
    rnd = random.SystemRandom()
    runs = []
    for i in ids:
        k = found[i]
        ref = _source_ref(db, k)
        ks = k.settings or {}
        settings = {"width": ks.get("width"), "height": ks.get("height"), "supports_seed": cm.spec.supports_seed,
                    "batch_edit_id": str(batch.id), "instruction": instruction}
        seed = rnd.randrange(1, 2**31 - 1) if cm.spec.supports_seed else None
        spec = {"shot_id": str(k.shot_id) if k.shot_id else None,
                "lock_test_id": str(k.lock_test_id) if k.lock_test_id else None, "tier": k.tier,
                "relation": "edit", "parent_id": str(k.id), "prompt_typed": instruction, "prompt_sent": sent,
                "prompt_parts": [{"text": sent, "source_kind": "typed",
                                  "source_ref": {"batch_edit_id": str(batch.id), "instruction": instruction,
                                                 "rule": "change only, keep everything else"}}],
                "chips": [], "references": [ref], "lock_versions": dict(k.lock_versions or {}),
                "model_id": model_id, "provider_id": cm.provider_id, "seed": seed, "settings": settings}
        runs.append(quotes.RunSpec(_request(model_id, sent, ref, seed, settings, params),
                                   {"kind": "keyframe", "keyframe": spec, "batch_edit_id": str(batch.id)},
                                   label=f"edit of keyframe v{k.n}"))
    try:
        q = quotes.create(db, auth, project.id, purpose=PURPOSE, runs=runs, via=via,
                          context={"batch_edit_id": str(batch.id), "kind": "batch_edit", "item_count": len(ids)})
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None
    batch.quote_id = q.id
    db.flush()
    return q, batch


def on_accept(db: DB, q: Quote, index: int, run: dict[str, Any]) -> dict[str, Any]:
    target = keyframes.on_accept(db, q, index, run)
    batch_id = (run.get("target") or {}).get("batch_edit_id")
    if batch_id and "keyframe" in (run.get("target") or {}):
        db.execute(text("update keyframes set batch_edit_id = :b where id = :k"),
                   {"b": batch_id, "k": target["keyframe_id"]})
    return target


def edits(db: DB, batch_id: uuid.UUID) -> list[Keyframe]:
    ids = [r[0] for r in db.execute(text("select id from keyframes where batch_edit_id = :b order by created_at"),
                                    {"b": batch_id})]
    ks = list(db.scalars(select(Keyframe).where(Keyframe.id.in_(ids)).order_by(Keyframe.created_at))) if ids else []
    keyframes.sync_states(db, ks)
    return ks


def items(db: DB, batch: BatchEdit) -> list[dict[str, Any]]:
    """Each original with its edit (before and after), in the order they were selected."""
    q = db.get(Quote, batch.quote_id) if batch.quote_id else None
    order = [((r.get("target") or {}).get("keyframe") or {}).get("parent_id")
             for r in ((q.request or {}).get("runs") or [])] if q else []
    by_parent: dict[str, Keyframe] = {}
    for e in edits(db, batch.id):
        cur = by_parent.get(str(e.parent_id))
        if cur is None or e.created_at > cur.created_at:
            by_parent[str(e.parent_id)] = e
    out = []
    for pid in order:
        if not pid:
            continue
        orig = db.get(Keyframe, uuid.UUID(pid))
        out.append({"original": orig, "edit": by_parent.get(pid)})
    return out


def quote_retry(db: DB, auth, project, batch: BatchEdit, edit: Keyframe, *, via: str = "app") -> Quote:
    """Quote one failed item again, from its own stored lineage; the same edit row runs again."""
    if (db.scalar(text("select batch_edit_id from keyframes where id = :k"), {"k": edit.id}) != batch.id
            or edit.id not in visible_ids(db, auth, project.id, [edit])):
        raise refused("not_found", "That keyframe is not an edit of this batch.", 404)
    keyframes.sync_states(db, [edit])
    if edit.state not in ("failed", "cancelled"):
        raise refused("not_retryable", f"Only a failed edit can be retried; this one is {edit.state}.")
    ref = (edit.references or [None])[0]
    if ref is None:
        raise refused("not_retryable", "This edit no longer names its source picture.")
    settings = dict(edit.settings or {})
    params = dict(settings.get("params") or {})
    req = _request(edit.model_id, edit.prompt_sent, ref, edit.seed, settings, params)
    run_id = db.scalar(text("select id from generation_runs where target->>'keyframe_id' = :k "
                            "order by started_at desc limit 1"), {"k": str(edit.id)})
    try:
        return quotes.create(db, auth, project.id, purpose=PURPOSE,
                             runs=[quotes.RunSpec(req, {"kind": "keyframe", "keyframe_id": str(edit.id)},
                                                  label="retry of one edit")],
                             context={"batch_edit_id": str(batch.id), "kind": "batch_edit_retry",
                                      "keyframe_id": str(edit.id)}, retry_of=run_id, via=via)
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None


def register() -> None:
    quotes.ACCEPT_HOOKS[PURPOSE] = on_accept


register()
