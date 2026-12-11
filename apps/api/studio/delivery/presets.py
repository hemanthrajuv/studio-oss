# SPDX-License-Identifier: AGPL-3.0-or-later
"""Delivery presets (delivery spec, "Platform presets"; design, "Delivery").

A preset fixes size, aspect handling, frame rate, codecs, bitrate and loudness. Built-ins live here, in
code; a company's own presets (table `delivery_presets`) override a built-in of the same key for that
company only and never change the built-in. `review_proxy` is also the settings of timeline preview renders
and `master` of timeline master renders (the timeline's own size and frame rate).

Settings keys:
  width, height        output size (None: the timeline's size)
  fps                  [num, den] or None (the timeline's rate)
  aspect               "crop" | "pad": how a different aspect is reached (per output, crop takes x_center)
  video                {"codec": "h264" | "prores_hq", "bitrate_kbps"?, "crf"?, "profile"?, "x264_preset"?}
  audio                {"codec": "aac" | "pcm", "bitrate_kbps"?, "sample_rate": 48000}
  container            "mp4" | "mov"
  loudness             {"i": LUFS, "tp": dBTP, "lra": LU}
  max_seconds          platform length limit (None: none)
  captions             whether the checklist expects caption files
"""
from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

H264_HIGH = {"codec": "h264", "profile": "high"}
AAC_320 = {"codec": "aac", "bitrate_kbps": 320, "sample_rate": 48000}
STREAMING = {"i": -14.0, "tp": -1.0, "lra": 11.0}

BUILTIN: dict[str, dict[str, Any]] = {
    "youtube_1080": {
        "name": "YouTube 16:9 1080p",
        "settings": {"width": 1920, "height": 1080, "fps": None, "aspect": "pad",
                     "video": {**H264_HIGH, "bitrate_kbps": 12000}, "audio": AAC_320, "container": "mp4",
                     "loudness": STREAMING, "max_seconds": None, "captions": True}},
    "youtube_4k": {
        "name": "YouTube 16:9 4K",
        "settings": {"width": 3840, "height": 2160, "fps": None, "aspect": "pad",
                     "video": {**H264_HIGH, "bitrate_kbps": 45000}, "audio": AAC_320, "container": "mp4",
                     "loudness": STREAMING, "max_seconds": None, "captions": True}},
    "vertical_1080x1920": {
        "name": "Vertical 9:16 (Reels, TikTok, Shorts)",
        "settings": {"width": 1080, "height": 1920, "fps": None, "aspect": "crop",
                     "video": {**H264_HIGH, "bitrate_kbps": 10000}, "audio": AAC_320, "container": "mp4",
                     "loudness": STREAMING, "max_seconds": 180, "captions": True,
                     "note": "Reels and Shorts take up to 180 s."}},
    "square_1080": {
        "name": "Square 1:1",
        "settings": {"width": 1080, "height": 1080, "fps": None, "aspect": "crop",
                     "video": {**H264_HIGH, "bitrate_kbps": 8000}, "audio": AAC_320, "container": "mp4",
                     "loudness": STREAMING, "max_seconds": None, "captions": True}},
    "broadcast_master": {
        "name": "Broadcast master (ProRes 422 HQ, EBU R128)",
        "settings": {"width": 1920, "height": 1080, "fps": None, "aspect": "pad",
                     "video": {"codec": "prores_hq"}, "audio": {"codec": "pcm", "sample_rate": 48000},
                     "container": "mov", "loudness": {"i": -23.0, "tp": -1.0, "lra": 15.0}, "max_seconds": None,
                     "captions": False}},
    "review_proxy": {
        "name": "Review proxy 720p",
        "settings": {"width": 1280, "height": 720, "fps": None, "aspect": "pad",
                     "video": {**H264_HIGH, "bitrate_kbps": 4000, "x264_preset": "veryfast"},
                     "audio": {"codec": "aac", "bitrate_kbps": 160, "sample_rate": 48000}, "container": "mp4",
                     "loudness": {"i": -16.0, "tp": -1.0, "lra": 11.0}, "max_seconds": None, "captions": False}},
}

# Timeline renders (not offered as delivery presets).
MASTER = {"name": "Timeline master",
          "settings": {"width": None, "height": None, "fps": None, "aspect": "pad",
                       "video": {**H264_HIGH, "crf": 16}, "audio": AAC_320, "container": "mp4",
                       "loudness": STREAMING, "max_seconds": None, "captions": False}}


class VideoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codec: Literal["h264", "prores_hq"] = "h264"
    profile: Literal["high", "main", "baseline"] | None = "high"
    bitrate_kbps: int | None = Field(None, ge=200, le=200000)
    crf: int | None = Field(None, ge=0, le=51)
    x264_preset: Literal["ultrafast", "veryfast", "fast", "medium", "slow"] | None = None


class AudioSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codec: Literal["aac", "pcm"] = "aac"
    bitrate_kbps: int | None = Field(None, ge=32, le=512)
    sample_rate: Literal[44100, 48000] = 48000


class Loudness(BaseModel):
    model_config = ConfigDict(extra="forbid")
    i: float = Field(-14.0, ge=-40, le=-5)
    tp: float = Field(-1.0, ge=-9, le=0)
    lra: float = Field(11.0, ge=1, le=20)


class PresetSettings(BaseModel):
    """A preset's settings as a company may write them."""
    model_config = ConfigDict(extra="forbid")
    width: int | None = Field(None, ge=16, le=8192)
    height: int | None = Field(None, ge=16, le=8192)
    fps: tuple[int, int] | None = None
    aspect: Literal["crop", "pad"] = "pad"
    video: VideoSettings = Field(default_factory=VideoSettings)
    audio: AudioSettings = Field(default_factory=AudioSettings)
    container: Literal["mp4", "mov"] = "mp4"
    loudness: Loudness = Field(default_factory=Loudness)
    max_seconds: int | None = Field(None, ge=1, le=6 * 3600)
    captions: bool = False
    note: str | None = Field(None, max_length=300)


def normalised(settings: dict[str, Any]) -> dict[str, Any]:
    s = PresetSettings.model_validate(settings).model_dump(mode="json")
    if s["video"]["codec"] == "prores_hq":
        s["container"] = "mov"
    if s["audio"]["codec"] == "pcm" and s["container"] == "mp4":
        s["container"] = "mov"
    if s["width"] is not None and s["width"] % 2:
        s["width"] += 1
    if s["height"] is not None and s["height"] % 2:
        s["height"] += 1
    return s


def builtin(key: str) -> dict[str, Any] | None:
    p = BUILTIN.get(key)
    return {"key": key, "name": p["name"], "settings": normalised(copy.deepcopy(p["settings"])), "builtin": True} \
        if p else None


def master() -> dict[str, Any]:
    return {"key": "master", "name": MASTER["name"], "settings": normalised(copy.deepcopy(MASTER["settings"])),
            "builtin": True}


def resolve(db, key: str) -> dict[str, Any] | None:
    """The preset `key` as the current company sees it: its own preset of that key, else the built-in."""
    from sqlalchemy import select

    from studio.edit.models import DeliveryPreset
    own = db.scalar(select(DeliveryPreset).where(DeliveryPreset.key == key)) if db is not None else None
    if own is not None:
        return {"key": own.key, "name": own.name, "settings": normalised(own.settings), "builtin": False}
    if key == "master":
        return master()
    return builtin(key)


def all_for_company(db) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from studio.edit.models import DeliveryPreset
    own = {p.key: p for p in db.scalars(select(DeliveryPreset).order_by(DeliveryPreset.name))}
    out = [resolve(db, k) for k in BUILTIN]
    for k, p in own.items():
        if k not in BUILTIN:
            out.append({"key": p.key, "name": p.name, "settings": normalised(p.settings), "builtin": False})
    return out
