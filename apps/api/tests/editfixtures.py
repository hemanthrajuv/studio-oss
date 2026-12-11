# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fixtures for edit-and-delivery tests: short ffmpeg `lavfi` sources (`testsrc2` pictures, `sine` tones)
stored as assets, and takes, audio clips and approvals written straight to the database.

No binary files live in the repo; every clip is made by ffmpeg when a test asks for it.
"""
from __future__ import annotations

import hashlib
import pathlib
import shutil
import subprocess
import tempfile
import uuid
from decimal import Decimal

import pytest

from studio.db import tenant_session
from studio.db.models import Asset
from studio.media.store import get_store

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg is not installed")


def make_av(path: pathlib.Path, seconds: float = 3.0, fps: int = 24, size: str = "320x180",
            tone_hz: int | None = 440, colour: str | None = None) -> pathlib.Path:
    """A `testsrc2` clip (or a flat colour) with an optional `sine` tone, H.264/AAC in MP4."""
    path.parent.mkdir(parents=True, exist_ok=True)
    src = f"color=c={colour}:s={size}:r={fps}:d={seconds}" if colour else f"testsrc2=s={size}:r={fps}:d={seconds}"
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src]
    if tone_hz:
        args += ["-f", "lavfi", "-i", f"sine=f={tone_hz}:r=48000:d={seconds}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "12"]
    args += ["-c:a", "aac", "-b:a", "128k", "-shortest"] if tone_hz else ["-an"]
    subprocess.run(args + [str(path)], check=True)
    return path


def make_tone(path: pathlib.Path, seconds: float = 3.0, freq: int = 440, volume_db: float = -12.0) -> pathlib.Path:
    """A steady `sine` tone as 48 kHz WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"sine=f={freq}:r=48000:d={seconds}", "-af", f"volume={volume_db}dB",
                    "-c:a", "pcm_s16le", str(path)], check=True)
    return path


def store_asset(company_id: str, project_id: str, path: pathlib.Path, content_type: str = "video/mp4") -> str:
    """Store a file as an asset of the project; returns the asset id."""
    data = path.read_bytes()
    asset_id = uuid.uuid4()
    key = f"{company_id}/{project_id}/{asset_id}"
    get_store().put(key, data, content_type)
    with tenant_session(company_id) as db:
        db.add(Asset(id=asset_id, company_id=uuid.UUID(company_id), project_id=uuid.UUID(project_id), key=key,
                     filename=path.name, content_type=content_type, size=len(data),
                     sha256=hashlib.sha256(data).hexdigest()))
    return str(asset_id)


def lavfi_asset(person, project_id: str, *, seconds: float = 3.0, fps: int = 24, tone_hz: int | None = 440,
                colour: str | None = None, size: str = "320x180") -> str:
    """A fresh lavfi clip stored as an asset of the project."""
    with tempfile.TemporaryDirectory(prefix="edit-fix-") as tmp:
        p = make_av(pathlib.Path(tmp) / "clip.mp4", seconds=seconds, fps=fps, tone_hz=tone_hz, colour=colour,
                    size=size)
        return store_asset(person.company_id, project_id, p)


def tone_asset(person, project_id: str, *, seconds: float = 3.0, freq: int = 440, volume_db: float = -12.0) -> str:
    with tempfile.TemporaryDirectory(prefix="edit-fix-") as tmp:
        p = make_tone(pathlib.Path(tmp) / "tone.wav", seconds=seconds, freq=freq, volume_db=volume_db)
        return store_asset(person.company_id, project_id, p, "audio/wav")


@pytest.fixture
def lavfi(person):
    """Factory: `lavfi(project_id, seconds=3, fps=24, tone_hz=440)` -> asset id of a stored test clip."""
    def make(project_id: str, **kw) -> str:
        return lavfi_asset(person, project_id, **kw)
    return make


# --- shots, takes, approvals and audio clips (written straight to the database) ---------------------

def shot(person, project_id: str, code: str, position: int, seconds: float = 3.0) -> str:
    from studio.preproduction.models import Shot
    with tenant_session(person.company_id) as db:
        s = Shot(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id), code=code,
                 position=position, seconds=Decimal(str(seconds)), keyframe_prompt=f"Shot {code}")
        db.add(s)
        db.flush()
        return str(s.id)


def pair(person, project_id: str, shot_id: str, pair_type: str = "take_whole") -> str:
    """A take pair (with the keyframe it animates) for a shot."""
    from sqlalchemy import text
    with tenant_session(person.company_id) as db:
        kf = db.execute(text("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id, state) "
                             "values (:c, :p, :s, 'mock:image', 'mock', 'ready') returning id"),
                        {"c": person.company_id, "p": project_id, "s": shot_id}).scalar()
        pid = db.execute(text("insert into take_pairs (company_id, project_id, shot_id, keyframe_id, pair_type, state) "
                              "values (:c, :p, :s, :k, :t, 'ready') returning id"),
                         {"c": person.company_id, "p": project_id, "s": shot_id, "k": kf, "t": pair_type}).scalar()
        return str(pid)


def take(person, project_id: str, shot_id: str, media_id: str | None, *, seconds: float = 3.0, fps: float = 24,
         n: int = 1, slot: str | None = None, pair_id: str | None = None, relation: str = "pair",
         model_id: str = "mock:video", ops: dict | None = None, width: int = 320, height: int = 180) -> str:
    from studio.takes.models import Take
    if relation == "pair" and pair_id is None:
        pair_id, slot = pair(person, project_id, shot_id), slot or "A"
    with tenant_session(person.company_id) as db:
        t = Take(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id),
                 shot_id=uuid.UUID(shot_id), n=n, slot=slot, relation=relation,
                 pair_id=uuid.UUID(pair_id) if pair_id else None,
                 media_id=uuid.UUID(media_id) if media_id else None, duration_s=Decimal(str(seconds)),
                 fps=Decimal(str(fps)), width=width, height=height, model_id=model_id,
                 provider_id=model_id.split(":", 1)[0], state="ready", ops=ops or {})
        db.add(t)
        db.flush()
        return str(t.id)


def approve(person, project_id: str, take_id: str, verdict: str = "approved") -> None:
    """A take verdict, as review-and-approval records it (newest verdict wins)."""
    from studio.review.models import Verdict
    with tenant_session(person.company_id) as db:
        db.add(Verdict(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id),
                       subject_kind="take", subject_id=uuid.UUID(take_id), verdict=verdict,
                       reason_code=None if verdict == "approved" else "other", note="",
                       by_user_id=uuid.UUID(person.me["user"]["id"]) if person.me.get("user") else None))


def audio_clip(person, project_id: str, media_id: str, kind: str = "voice", seconds: float = 3.0,
               line_text: str | None = None) -> str:
    """A ready audio clip (voice with an optional line, or music)."""
    from studio.takes.models import AudioClip, VoiceLine
    with tenant_session(person.company_id) as db:
        line_id = None
        if line_text is not None:
            line = VoiceLine(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id),
                             text=line_text)
            db.add(line)
            db.flush()
            line_id = line.id
        c = AudioClip(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id), kind=kind,
                      line_id=line_id, media_id=uuid.UUID(media_id), duration_s=Decimal(str(seconds)),
                      model_id="mock:audio", provider_id="mock", state="ready", chosen=True)
        db.add(c)
        db.flush()
        return str(c.id)
