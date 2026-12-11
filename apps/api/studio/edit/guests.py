# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a guest (client or outside reviewer) sees of timelines and renders.

A guest sees only the shots shared with them (`studio.people.shares`), and none of the team's working
material. Allowlists, not blocklists: a guest gets a clip's place (track, id, shot, timing) and its source
take, nothing else (no alternates, grade, gain, notes or needs-a-look). A render is a picture of every clip in
it, so a guest sees a render only when every shot in it is shared with them, and then without the model,
provider, ffmpeg command, error or settings beyond the output size.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.people import shares
from studio.preproduction.shots import SHOT

CLIP_FIELDS = ("id", "shot_id", "at", "src_in", "src_out")
SOURCE_FIELDS = {"take": ("type", "take_id", "version"), "audio_clip": ("type", "clip_id"), "asset": ("type",)}
RENDER_CLIP_FIELDS = ("track", "kind", "clip_id", "at", "src_in", "src_out", "shot_id", "shot_code", "take_id",
                      "take_n", "take_slot")


def is_guest(db: DB, auth, project_id: uuid.UUID) -> bool:
    return shares.is_guest(shares._effective_role(db, auth, project_id))


def _take_shots(db: DB, take_ids: set[str]) -> dict[str, str]:
    from studio.takes.models import Take
    ids = []
    for t in take_ids:
        try:
            ids.append(uuid.UUID(str(t)))
        except (TypeError, ValueError):
            pass
    if not ids:
        return {}
    return {str(i): str(s) for i, s in db.execute(select(Take.id, Take.shot_id).where(Take.id.in_(ids)))}


def _clip_shots(c: dict[str, Any], take_shots: dict[str, str]) -> set[str]:
    """Every shot a clip shows: the clip's own `shot_id` and, for a take source, the take's real shot from
    the takes table (a document's `shot_id` alone is never trusted). Empty for a clip tied to no shot."""
    src = c.get("source") or {}
    out = {str(c["shot_id"])} if c.get("shot_id") else set()
    if src.get("type") == "take":
        out.add(take_shots.get(str(src.get("take_id"))) or "unknown-take")
    return out


def _visible_shots(db: DB, auth, project_id: uuid.UUID, shot_ids: set[str]) -> set[str]:
    ids = set()
    for s in shot_ids:
        try:
            ids.add(uuid.UUID(s))
        except (TypeError, ValueError):
            pass
    return {str(s) for s in shares.visible(db, auth, project_id, SHOT, ids)}


def doc_for_guest(db: DB, auth, project_id: uuid.UUID, d: dict[str, Any]) -> dict[str, Any]:
    """A timeline document cut down to the guest's shots. A clip tied to a shot is kept only when every
    shot it shows is shared (fails closed); it keeps its place and source take. A video clip tied to no shot
    is left out. A sound clip tied to no shot keeps its place and only its source type."""
    clips = [c for t in d.get("tracks", []) for c in t.get("clips", [])]
    take_shots = _take_shots(db, {str((c.get("source") or {}).get("take_id")) for c in clips
                                  if (c.get("source") or {}).get("type") == "take"})
    all_shots = set().union(*(_clip_shots(c, take_shots) for c in clips)) if clips else set()
    seen = _visible_shots(db, auth, project_id, all_shots)
    tracks = []
    for t in d.get("tracks", []):
        kept = []
        for c in t.get("clips", []):
            shots = _clip_shots(c, take_shots)
            if (not shots and t.get("kind") == "video") or not shots <= seen:
                continue
            src = c.get("source") or {}
            out = {k: c.get(k) for k in CLIP_FIELDS}
            if shots:
                out["shot_id"] = c.get("shot_id") or next(iter(shots))
                out["source"] = {k: src.get(k) for k in SOURCE_FIELDS.get(src.get("type"), ("type",))}
            else:
                out["shot_id"] = None
                out["source"] = {"type": src.get("type")}
            kept.append(out)
        tracks.append({"id": t.get("id"), "kind": t.get("kind"), "clips": kept})
    return {"schema": d.get("schema"), "fps": d.get("fps"), "width": d.get("width"), "height": d.get("height"),
            "tracks": tracks, "markers": []}


def render_visible(db: DB, auth, project_id: uuid.UUID, clips: list[dict[str, Any]]) -> bool:
    """Whether a guest may see a render: it shows at least one video clip and every video clip resolves to
    shots that are all shared with them (a video clip with no shot fails closed)."""
    video = [c for c in clips if c.get("kind") == "video"]
    if not video:
        return False
    take_shots = _take_shots(db, {str(c.get("take_id")) for c in video if c.get("take_id")})
    per_clip = []
    for c in video:
        shots = {str(c["shot_id"])} if c.get("shot_id") else set()
        if c.get("take_id"):
            shots.add(take_shots.get(str(c["take_id"])) or "unknown-take")
        if not shots:
            return False
        per_clip.append(shots)
    wanted = set().union(*per_clip)
    return _visible_shots(db, auth, project_id, wanted) == wanted


def render_clips_for_guest(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: c.get(k) for k in RENDER_CLIP_FIELDS if k in c} for c in clips if c.get("kind") == "video"]
