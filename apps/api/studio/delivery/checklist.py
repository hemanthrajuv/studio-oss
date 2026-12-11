# SPDX-License-Identifier: AGPL-3.0-or-later
"""The delivery checklist (delivery spec, "Checklist"; design, "Delivery").

Automatic items are worked out every time the delivery is read, from its outputs and its timeline version:
  loudness_ok       every output measured within 1 LU of its preset's target and at or under its true peak
  duration_ok       every output lasts the timeline's length at its frame rate, within the preset's limit
  no_needs_a_look   no clip of the delivered version needs a look (re-approved shots, newer audio)
  licences_ok       no model in any clip's take lineage (take, parent takes, selects sources, keyframe) has
                    a licence warning for the project's intended use and territories
  captions_present  only when an output's preset asks for captions: the delivery has caption lines
Manual items are ticked by a person: music_rights_cleared, credits_checked, and client_approved in team
workspaces only (it passes by itself when an output's client-review deliverable is approved).
States: pass, fail, open (not decided yet: still rendering) and ticked (manual).
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.edit import doc, timelines
from studio.edit.models import Delivery, DeliveryCheckItem, DeliveryOutput, Render

AUTO = ("loudness_ok", "duration_ok", "no_needs_a_look", "licences_ok", "captions_present")
MANUAL = ("music_rights_cleared", "credits_checked", "client_approved")
LABELS = {
    "loudness_ok": "Loudness on target", "duration_ok": "Length right", "no_needs_a_look": "No clip needs a look",
    "licences_ok": "Model licences allow this use", "captions_present": "Captions ready",
    "music_rights_cleared": "Music rights cleared", "credits_checked": "Credits checked",
    "client_approved": "Client approved",
}
DONE_STATES = ("pass", "ticked")


def item(key: str, kind: str, state: str, detail: dict[str, Any] | None = None, **extra) -> dict[str, Any]:
    return {"key": key, "kind": kind, "label": LABELS[key], "state": state, "detail": detail or {}, **extra}


def _take_models(db: DB, take_id: uuid.UUID, seen: set[uuid.UUID] | None = None) -> list[str]:
    """Models in a take's lineage: the take, the takes it came from and its keyframe."""
    from studio.takes.models import Take
    seen = seen if seen is not None else set()
    if take_id in seen:
        return []
    seen.add(take_id)
    t = db.get(Take, take_id)
    if t is None:
        return []
    out = [t.model_id] if t.model_id else []
    if t.keyframe_id is not None:
        from studio.generation.models import Keyframe
        k = db.get(Keyframe, t.keyframe_id)
        if k is not None and getattr(k, "model_id", None):
            out.append(k.model_id)
    if t.parent_take_id is not None:
        out += _take_models(db, t.parent_take_id, seen)
    for r in (t.ops or {}).get("selects") or []:
        try:
            out += _take_models(db, uuid.UUID(str(r.get("take_id"))), seen)
        except (TypeError, ValueError):
            pass
    return out


def licence_problems(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, tl: doc.Timeline) -> list[dict]:
    from studio.generation import licences
    from studio.takes.models import AudioClip
    problems = []
    cache: dict[str, list] = {}
    for _, c in tl.clips():
        if c.source.type == "take":
            models = _take_models(db, c.source.take_id)
        elif c.source.type == "audio_clip":
            a = db.get(AudioClip, c.source.clip_id)
            models = [a.model_id] if a is not None and a.model_id else []
        else:
            models = []
        for m in dict.fromkeys(models):
            if m not in cache:
                cache[m] = licences.warnings_for(db, company_id, project_id, m)
            for w in cache[m]:
                problems.append({"clip_id": c.id, "model_id": m, "code": w.code, "message": w.message})
    return problems


def compute(db: DB, d: Delivery, outputs: list[DeliveryOutput], renders: dict[uuid.UUID, Render], tl: doc.Timeline,
            team: bool, client_approved: bool, caption_count: int) -> list[dict[str, Any]]:
    from studio.edit import ffmpeg
    items: list[dict[str, Any]] = []
    rs = [renders.get(o.render_id) for o in outputs]
    pending = any(r is None or r.state in ("queued", "running") for r in rs)
    # loudness
    bad = []
    for o, r in zip(outputs, rs, strict=True):
        if r is None or r.state != "ready":
            continue
        target = ((o.preset or {}).get("settings") or {}).get("loudness") or {}
        if r.silent or r.lufs_i is None:
            bad.append({"preset": o.preset_key, "problem": "silent"})
        elif target and (abs(float(r.lufs_i) - float(target["i"])) > 1.0
                         or float(r.true_peak_db) > float(target["tp"]) + 1e-6):
            bad.append({"preset": o.preset_key, "lufs_i": float(r.lufs_i), "true_peak_db": float(r.true_peak_db),
                        "target": target})
    failed = [o.preset_key for o, r in zip(outputs, rs, strict=True) if r is not None and r.state == "failed"]
    state = "fail" if bad or failed else ("open" if pending else "pass")
    items.append(item("loudness_ok", "auto", state, {"outputs": bad, "failed": failed}))
    # duration
    bad = []
    for o, r in zip(outputs, rs, strict=True):
        if r is None or r.state != "ready":
            continue
        out = (r.settings or {}).get("output") or {}
        want = ffmpeg._out_frames(tl, ffmpeg.Output(width=1, height=1, fps=tuple(out.get("fps") or tl.fps)))
        limit = ((o.preset or {}).get("settings") or {}).get("max_seconds")
        secs = tl.length * tl.fps[1] / tl.fps[0]
        if r.duration_frames != want:
            bad.append({"preset": o.preset_key, "frames": r.duration_frames, "expected": want})
        elif limit and secs > limit:
            bad.append({"preset": o.preset_key, "seconds": round(secs, 3), "max_seconds": limit})
    items.append(item("duration_ok", "auto", "fail" if bad or failed else ("open" if pending else "pass"),
                      {"outputs": bad}))
    # needs a look
    looks = timelines.needs_look(db, d.project_id, tl)
    items.append(item("no_needs_a_look", "auto", "fail" if looks else "pass", {"clips": sorted(looks)}))
    # licences
    probs = licence_problems(db, d.company_id, d.project_id, tl)
    items.append(item("licences_ok", "auto", "fail" if probs else "pass", {"problems": probs}))
    # captions, only when a preset asks
    if any(((o.preset or {}).get("settings") or {}).get("captions") for o in outputs):
        items.append(item("captions_present", "auto", "pass" if caption_count else "fail", {"lines": caption_count}))
    # manual
    rows = {c.key: c for c in db.scalars(select(DeliveryCheckItem).where(DeliveryCheckItem.delivery_id == d.id))}
    for key in MANUAL:
        if key == "client_approved" and not team:
            continue
        row = rows.get(key)
        if key == "client_approved" and client_approved:
            items.append(item(key, "manual", "pass", {"by": "client review"}))
        elif row is not None and row.state == "ticked":
            items.append(item(key, "manual", "ticked", row.detail or {}, ticked_by=row.ticked_by,
                              ticked_at=row.ticked_at))
        else:
            items.append(item(key, "manual", "open"))
    return items


def open_items(items: list[dict[str, Any]]) -> list[str]:
    return [i["key"] for i in items if i["state"] not in DONE_STATES]
