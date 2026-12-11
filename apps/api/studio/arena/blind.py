# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blind copies of arena outputs (evals-and-arena 5.1): metadata stripped and stored under opaque keys.

Images are re-encoded from their pixels only (no text chunks, EXIF, XMP or C2PA); videos are re-muxed with
`ffmpeg -map_metadata -1 -map_chapters -1 -c copy` and with the encoder tag removed. The copy's object key and
filename are a random id, so neither the URL nor the file names the model, prompt or version."""
from __future__ import annotations

import hashlib
import io
import pathlib
import subprocess
import tempfile
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

IMAGE_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
VIDEO_EXT = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm"}
DEMUXER = {"video/mp4": "mov", "video/quicktime": "mov", "video/webm": "matroska"}  # never ffmpeg's own guess


class NotBlindable(Exception):
    pass


def strip_image(data: bytes, content_type: str) -> bytes:
    from PIL import Image
    fmt = IMAGE_FORMATS[content_type]
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        clean = Image.frombytes(im.mode, im.size, im.tobytes())  # pixels only, no info dict
        if im.mode == "P" and im.getpalette():
            clean.putpalette(im.getpalette())
    out = io.BytesIO()
    clean.save(out, fmt, **({"quality": 95} if fmt == "JPEG" else {}))  # no pnginfo, exif or icc passed on
    return out.getvalue()


def strip_video(data: bytes, content_type: str) -> bytes:
    ext = VIDEO_EXT[content_type]
    with tempfile.TemporaryDirectory() as d:
        src, dst = pathlib.Path(d) / f"in{ext}", pathlib.Path(d) / f"out{ext}"
        src.write_bytes(data)
        # The demuxer is forced from the asset's sniffed type and only local files may be opened, so a file posing
        # as a video (a playlist, a concat list) cannot make ffmpeg read other files or reach the network.
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-protocol_whitelist", "file",
               "-f", DEMUXER[content_type], "-i", str(src), "-map", "0", "-map_metadata",
               "-1", "-map_chapters", "-1", "-c", "copy", "-fflags", "+bitexact", "-flags:v", "+bitexact",
               "-flags:a", "+bitexact"]
        if ext in (".mp4", ".mov"):
            cmd += ["-movflags", "+faststart"]
        r = subprocess.run([*cmd, str(dst)], capture_output=True, timeout=600)
        if r.returncode != 0:
            raise NotBlindable(r.stderr.decode(errors="replace")[-400:])
        return dst.read_bytes()


def strip(data: bytes, content_type: str) -> bytes:
    if content_type in IMAGE_FORMATS:
        return strip_image(data, content_type)
    if content_type in VIDEO_EXT:
        return strip_video(data, content_type)
    raise NotBlindable(f"cannot blind {content_type}")


def media_kind(content_type: str) -> str:
    return "video" if content_type.startswith("video/") else "image"


def copy(db: Session, asset_id, *, company_id, project_id) -> tuple[uuid.UUID, str]:
    """A blind copy of an asset as a new asset in `project_id`; (asset id, content type)."""
    from studio.media.store import get_store
    row = db.execute(text("select key, content_type from assets where id = :i"), {"i": str(asset_id)}).first()
    if row is None:
        raise NotBlindable("the output's file is gone")
    store = get_store()
    data = strip(store.get(row.key), row.content_type)
    new_id = uuid.uuid4()
    ext = (VIDEO_EXT.get(row.content_type) or "." + IMAGE_FORMATS[row.content_type].lower()).replace("jpeg", "jpg")
    key = f"{company_id}/{project_id}/{new_id}"
    store.put(key, data, row.content_type)
    db.execute(text("insert into assets (id, company_id, project_id, key, filename, content_type, size, sha256) "
                    "values (:i, :c, :p, :k, :f, :t, :s, :h)"),
               {"i": new_id, "c": str(company_id), "p": str(project_id), "k": key, "f": f"{new_id}{ext}",
                "t": row.content_type, "s": len(data), "h": hashlib.sha256(data).hexdigest()})
    return new_id, row.content_type
