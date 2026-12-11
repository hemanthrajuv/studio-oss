# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenTimelineIO export (delivery spec, "Interchange"; design, "Delivery").

One OTIO track per timeline track (V1 video, A1..A3 audio), gaps where nothing plays, each clip an
`ExternalReference` to `media/<asset_id>.<ext>` with its source range in frames at the timeline's rate, and
Studio's ids (clip, shot, source) in the clip's metadata. `edit.otio` (render pool) writes the `.otio` file,
or a zip with the file and every referenced media file by that relative path, and stores it as an asset.
"""
from __future__ import annotations

import io
import mimetypes
import pathlib
import tempfile
import uuid
import zipfile
from typing import Any

import opentimelineio as otio
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset
from studio.edit import doc
from studio.jobs.context import JobContext
from studio.jobs.registry import handler

KIND = "edit.otio"


def media_of(db: DB, c: doc.Clip) -> Asset | None:
    from studio.takes.models import AudioClip, Take
    s = c.source
    if s.type == "take":
        t = db.get(Take, s.take_id)
        mid = t.media_id if t else None
    elif s.type == "audio_clip":
        a = db.get(AudioClip, s.clip_id)
        mid = a.media_id if a else None
    else:
        mid = s.asset_id
    return db.get(Asset, mid) if mid else None


def ext_of(a: Asset) -> str:
    suffix = pathlib.PurePath(a.filename or "").suffix.lower().lstrip(".")
    if suffix.isalnum() and 0 < len(suffix) <= 5:
        return suffix
    guess = mimetypes.guess_extension(a.content_type or "") or ".bin"
    return guess.lstrip(".")


def build(tl: doc.Timeline, name: str, media: dict[str, str]) -> otio.schema.Timeline:
    """`media`: clip id -> relative media path (`media/<asset_id>.<ext>`)."""
    rate = tl.fps[0] / tl.fps[1]

    def rt(frames: int) -> otio.opentime.RationalTime:
        return otio.opentime.RationalTime(frames, rate)

    out = otio.schema.Timeline(name=name)
    out.global_start_time = rt(0)
    for t in tl.tracks:
        kind = otio.schema.TrackKind.Video if t.kind == "video" else otio.schema.TrackKind.Audio
        track = otio.schema.Track(name=t.id, kind=kind)
        track.metadata["studio"] = {"kind": t.kind, "gain_db": t.gain_db}
        cursor = 0
        for c in doc.ordered(t):
            if c.at > cursor:
                track.append(otio.schema.Gap(source_range=otio.opentime.TimeRange(rt(0), rt(c.at - cursor))))
            ref = otio.schema.ExternalReference(target_url=media.get(c.id, ""))
            clip = otio.schema.Clip(name=c.id, media_reference=ref,
                                    source_range=otio.opentime.TimeRange(rt(c.src_in), rt(c.length)))
            clip.metadata["studio"] = {"clip_id": c.id, "shot_id": str(c.shot_id) if c.shot_id else None,
                                       "source": c.source.model_dump(mode="json"), "gain_db": c.gain_db,
                                       "fade_in": c.fade_in, "fade_out": c.fade_out}
            track.append(clip)
            cursor = c.end
        out.tracks.append(track)
    out.metadata["studio"] = {"fps": list(tl.fps), "width": tl.width, "height": tl.height}
    return out


def clips_of(t: otio.schema.Timeline) -> list[tuple[str, str, int, int, int]]:
    """(track, clip, at, src_in, length) in frames, read back from an OTIO timeline."""
    out = []
    for track in t.tracks:
        at = 0
        for item in track:
            n = int(round(item.source_range.duration.value))
            if isinstance(item, otio.schema.Clip):
                out.append((track.name, item.name, at, int(round(item.source_range.start_time.value)), n))
            at += n
    return out


def export(db: DB, tl: doc.Timeline, name: str) -> tuple[otio.schema.Timeline, dict[str, Asset]]:
    media, assets = {}, {}
    for _, c in tl.clips():
        a = media_of(db, c)
        if a is not None:
            media[c.id] = f"media/{a.id}.{ext_of(a)}"
            assets[media[c.id]] = a
    return build(tl, name, media), assets


@handler(KIND, pool="render", max_attempts=1)
def otio_job(ctx: JobContext) -> dict[str, Any]:
    from studio.edit.models import Timeline, TimelineVersion
    from sqlalchemy import select

    from studio.media.store import get_store
    tid, n = uuid.UUID(ctx.input["timeline_id"]), int(ctx.input["version"])
    with tenant_session(ctx.company_id) as db:
        t = db.get(Timeline, tid)
        v = db.scalar(select(TimelineVersion).where(TimelineVersion.timeline_id == tid, TimelineVersion.version == n))
        if t is None or v is None:
            raise LookupError("the timeline version is gone")
        tl = doc.parse(v.doc)
        ot, assets = export(db, tl, f"{t.name} v{n}")
        keys = {rel: a.key for rel, a in assets.items()}
        project_id = t.project_id
    text = otio.adapters.write_to_string(ot, "otio_json")
    name = f"timeline-v{n}"
    with tempfile.TemporaryDirectory(prefix="otio-") as tmp:
        if ctx.input.get("with_media"):
            path = pathlib.Path(tmp) / f"{name}.zip"
            store = get_store()
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(f"{name}.otio", text)
                for i, (rel, key) in enumerate(sorted(keys.items())):
                    ctx.progress(f"Adding media {i + 1} of {len(keys)}")
                    z.writestr(rel, store.get(key))
            ctype = "application/zip"
        else:
            path = pathlib.Path(tmp) / f"{name}.otio"
            path.write_text(text)
            ctype = "application/json"
        data = path.read_bytes()
        asset_id = _store(ctx, project_id, path.name, data, ctype)
    return {"asset_id": str(asset_id), "filename": path.name, "clips": len(clips_of(ot)),
            "media": len(keys) if ctx.input.get("with_media") else 0}


def _store(ctx: JobContext, project_id: uuid.UUID, filename: str, data: bytes, ctype: str) -> uuid.UUID:
    import hashlib

    from studio.media.store import get_store
    asset_id = uuid.uuid4()
    key = f"{ctx.company_id}/{project_id}/{asset_id}"
    get_store().put(key, data, ctype)
    with tenant_session(ctx.company_id) as db:
        db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=project_id, key=key, filename=filename,
                     content_type=ctype, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                     created_by=ctx.job.created_by))
    return asset_id


def read_back(data: bytes, zipped: bool) -> otio.schema.Timeline:
    if zipped:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next(n for n in z.namelist() if n.endswith(".otio"))
            return otio.adapters.read_from_string(z.read(name).decode(), "otio_json")
    return otio.adapters.read_from_string(data.decode(), "otio_json")

