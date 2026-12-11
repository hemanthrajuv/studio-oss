# SPDX-License-Identifier: AGPL-3.0-or-later
"""The timeline document, `studio.timeline/1` (timeline spec, "Timeline document"; design, "Timeline JSON").

Every time is an integer frame at the document's frame rate. `at` is the clip's absolute start on the
record side; `src_in`/`src_out` are the source range, `src_out` exclusive, so a clip lasts
`src_out - src_in` frames. Source media is conformed to the timeline's frame rate by the proxy and render
steps, never by fractional arithmetic here.

Sources: a take (`take_id`, `version` = the take's number, for display), an audio clip from takes-and-edits
(`clip_id` and its `asset_id`), or any stored asset (`asset_id`).

`check(doc, lengths)` refuses, naming the clip: an out frame at or before its in frame, a negative start,
two clips overlapping on one track, a duplicate clip id, a range outside the source's length (`lengths`
maps `source_key(source)` to frames; a source missing from it is not length-checked), a take on an audio
track or audio on the video track.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

SCHEMA = "studio.timeline/1"
TRACK_KINDS = ("video", "voice", "music", "effects")
MAX_CLIPS = 2000
MAX_FRAMES = 24 * 60 * 60 * 6  # six hours at 24 fps


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Grade(_M):
    lut_asset_id: uuid.UUID | None = None
    exposure: float = Field(0.0, ge=-4, le=4, description="Stops.")
    contrast: float = Field(1.0, ge=0, le=3)
    saturation: float = Field(1.0, ge=0, le=3)
    temperature: float = Field(0.0, ge=-1, le=1, description="-1 cool .. +1 warm.")

    def is_neutral(self) -> bool:
        return (self.lut_asset_id is None and self.exposure == 0 and self.contrast == 1 and self.saturation == 1
                and self.temperature == 0)


class TakeSource(_M):
    type: Literal["take"] = "take"
    take_id: uuid.UUID
    version: int | None = None


class AudioClipSource(_M):
    type: Literal["audio_clip"] = "audio_clip"
    clip_id: uuid.UUID
    asset_id: uuid.UUID | None = None


class AssetSource(_M):
    type: Literal["asset"] = "asset"
    asset_id: uuid.UUID


Source = Annotated[TakeSource | AudioClipSource | AssetSource, Field(discriminator="type")]


class Clip(_M):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    shot_id: uuid.UUID | None = None
    source: Source
    src_in: int = Field(ge=0)
    src_out: int
    at: int = Field(ge=0, le=MAX_FRAMES)
    gain_db: float = Field(0.0, ge=-60, le=24)
    fade_in: int = Field(0, ge=0)
    fade_out: int = Field(0, ge=0)
    grade: Grade | None = None
    text: str | None = Field(None, max_length=2000, description="A voice clip's line, for captions.")
    alternates: list[Source] = Field(default_factory=list, max_length=8,
                                     description="Other versions of the source (e.g. original and upscaled).")

    @property
    def length(self) -> int:
        return self.src_out - self.src_in

    @property
    def end(self) -> int:
        return self.at + self.length


class Track(_M):
    id: str = Field(min_length=1, max_length=16)
    kind: Literal["video", "voice", "music", "effects"]
    gain_db: float = Field(0.0, ge=-60, le=24)
    clips: list[Clip] = Field(default_factory=list)


class Ducking(_M):
    on: bool = True
    depth_db: float = Field(9.0, ge=0, le=40)
    attack_ms: int = Field(150, ge=0, le=5000)
    release_ms: int = Field(400, ge=0, le=10000)


class Mix(_M):
    ducking: Ducking = Field(default_factory=Ducking)


class Marker(_M):
    at: int = Field(ge=0)
    label: str = Field("", max_length=200)


class Timeline(_M):
    schema_: Literal["studio.timeline/1"] = Field(SCHEMA, alias="schema")
    fps: tuple[int, int] = (24, 1)
    width: int = Field(1920, ge=16, le=8192)
    height: int = Field(1080, ge=16, le=8192)
    mix: Mix = Field(default_factory=Mix)
    tracks: list[Track]
    markers: list[Marker] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @field_validator("fps")
    @classmethod
    def _fps(cls, v: tuple[int, int]) -> tuple[int, int]:
        if v[0] <= 0 or v[1] <= 0 or v[0] / v[1] > 240:
            raise ValueError("fps must be a positive rate up to 240")
        return v

    @property
    def rate(self) -> float:
        return self.fps[0] / self.fps[1]

    def track(self, kind: str) -> Track | None:
        return next((t for t in self.tracks if t.kind == kind), None)

    def clips(self) -> list[tuple[Track, Clip]]:
        return [(t, c) for t in self.tracks for c in t.clips]

    def find(self, clip_id: str) -> tuple[Track, Clip] | None:
        return next(((t, c) for t, c in self.clips() if c.id == clip_id), None)

    @property
    def length(self) -> int:
        return max((c.end for _, c in self.clips()), default=0)

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)


class Invalid(ValueError):
    """The document breaks a rule; `clip` names the clip when one is at fault."""

    def __init__(self, code: str, message: str, clip: str | None = None):
        super().__init__(message)
        self.code, self.message, self.clip = code, message, clip


def empty(fps: tuple[int, int] = (24, 1), width: int = 1920, height: int = 1080) -> Timeline:
    return Timeline(fps=fps, width=width, height=height,
                    tracks=[Track(id="V1", kind="video"), Track(id="A1", kind="voice"), Track(id="A2", kind="music"),
                            Track(id="A3", kind="effects")])


def parse(data: dict[str, Any]) -> Timeline:
    """A document from JSON, or Invalid with the first problem in words."""
    try:
        return Timeline.model_validate(data)
    except ValidationError as e:
        err = e.errors()[0]
        where = ".".join(str(x) for x in err["loc"])
        raise Invalid("bad_document", f"{where}: {err['msg']}") from None


_SOURCE = TypeAdapter(Source)


def parse_source(data: dict[str, Any]) -> TakeSource | AudioClipSource | AssetSource:
    return _SOURCE.validate_python(data)


def source_key(s: Any) -> str:
    if s.type == "take":
        return f"take:{s.take_id}"
    if s.type == "audio_clip":
        return f"audio_clip:{s.clip_id}"
    return f"asset:{s.asset_id}"


def check(tl: Timeline, lengths: dict[str, int] | None = None) -> Timeline:
    lengths = lengths or {}
    seen: set[str] = set()
    track_ids: set[str] = set()
    total = 0
    for t in tl.tracks:
        if t.id in track_ids:
            raise Invalid("duplicate_track", f"Track {t.id} appears twice.")
        track_ids.add(t.id)
        for c in t.clips:
            total += 1
            if c.id in seen:
                raise Invalid("duplicate_clip", f"Clip {c.id} appears twice.", c.id)
            seen.add(c.id)
            if c.src_out <= c.src_in:
                raise Invalid("empty_range", f"Clip {c.id}: the out frame ({c.src_out}) must be after the in frame "
                                             f"({c.src_in}).", c.id)
            if c.end > MAX_FRAMES:
                raise Invalid("too_long", f"Clip {c.id} ends past the longest timeline Studio renders.", c.id)
            if c.fade_in + c.fade_out > c.length:
                raise Invalid("fades_too_long", f"Clip {c.id}: the fades are longer than the clip.", c.id)
            if t.kind == "video" and c.source.type == "audio_clip":
                raise Invalid("wrong_track", f"Clip {c.id} is audio on the video track.", c.id)
            if t.kind != "video" and c.source.type == "take":
                raise Invalid("wrong_track", f"Clip {c.id} is a take on the {t.kind} track.", c.id)
            n = lengths.get(source_key(c.source))
            if n is not None and c.src_out > n:
                raise Invalid("outside_source", f"Clip {c.id} asks for frames up to {c.src_out} but its source has "
                                                f"{n} frames.", c.id)
        ordered = sorted(t.clips, key=lambda c: (c.at, c.end))
        for a, b in zip(ordered, ordered[1:], strict=False):
            if b.at < a.end:
                raise Invalid("overlap", f"Clips {a.id} and {b.id} overlap on track {t.id} (frames {b.at}–{a.end}).",
                              b.id)
    if total > MAX_CLIPS:
        raise Invalid("too_many_clips", f"A timeline holds at most {MAX_CLIPS} clips.")
    return tl


def ordered(t: Track) -> list[Clip]:
    return sorted(t.clips, key=lambda c: (c.at, c.id))


def timecode(frame: int, fps: tuple[int, int]) -> str:
    """HH:MM:SS:FF at the nominal (rounded) frame rate."""
    base = max(1, round(fps[0] / fps[1]))
    ff = frame % base
    s = frame // base
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{ff:02d}"
