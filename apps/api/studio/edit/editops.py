# SPDX-License-Identifier: AGPL-3.0-or-later
"""Edit operations on a timeline document (browser-editor spec; design, "Edit operations").

One list of operations is applied in order to a copy of the document; the caller validates the result and
saves it as one version, so a batch is all or nothing. The editor, the copilot and MCP send the same ops.

Positions are absolute record frames. Only what an op names moves:
- `trim {clip, src_in?, src_out?, ripple}`: a head trim without ripple keeps the clip's later frames where
  they were (its start moves by the trimmed amount); with ripple the clip keeps its start. A tail trim
  without ripple leaves a gap; with ripple, later clips on the same track move by the change in length.
- `move {clip, at | before_clip}`: to an absolute frame, or into another clip's place on the same track
  (the gap it leaves closes and the clips from the target on move along by its length).
- `split {clip, frame}`: at a record frame strictly inside the clip; the second part gets a new id.
- `delete {clip, ripple}`, `insert {track, source, src_in, src_out, at | before_clip}`,
  `swap_source {clip, source}`, `set_gain {clip | track, db}`, `set_fade {clip, in, out}`,
  `set_grade {clip, grade}`, `set_mix {ducking}`.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from studio.edit.doc import Clip, Ducking, Grade, Source, Timeline, Track

MAX_OPS = 200


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Trim(_Op):
    op: Literal["trim"] = "trim"
    clip: str
    src_in: int | None = Field(None, ge=0)
    src_out: int | None = None
    ripple: bool = False


class Move(_Op):
    op: Literal["move"] = "move"
    clip: str
    at: int | None = Field(None, ge=0)
    before_clip: str | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.at is None) == (self.before_clip is None):
            raise ValueError("give either at or before_clip")
        return self


class Split(_Op):
    op: Literal["split"] = "split"
    clip: str
    frame: int = Field(ge=0, description="Record frame where the second part starts.")
    new_id: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")


class Delete(_Op):
    op: Literal["delete"] = "delete"
    clip: str
    ripple: bool = False


class Insert(_Op):
    op: Literal["insert"] = "insert"
    track: str
    source: Source
    src_in: int = Field(ge=0)
    src_out: int
    at: int | None = Field(None, ge=0)
    before_clip: str | None = None
    id: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    shot_id: uuid.UUID | None = None
    text: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _one(self):
        if (self.at is None) == (self.before_clip is None):
            raise ValueError("give either at or before_clip")
        return self


class SwapSource(_Op):
    op: Literal["swap_source"] = "swap_source"
    clip: str
    source: Source
    keep_alternate: bool = Field(True, description="Keep the old source among the clip's alternates.")


class SetGain(_Op):
    op: Literal["set_gain"] = "set_gain"
    clip: str | None = None
    track: str | None = None
    db: float = Field(ge=-60, le=24)

    @model_validator(mode="after")
    def _one(self):
        if (self.clip is None) == (self.track is None):
            raise ValueError("give either clip or track")
        return self


class SetFade(_Op):
    op: Literal["set_fade"] = "set_fade"
    clip: str
    in_: int | None = Field(None, alias="in", ge=0)
    out: int | None = Field(None, ge=0)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SetGrade(_Op):
    op: Literal["set_grade"] = "set_grade"
    clip: str
    grade: Grade | None


class SetMix(_Op):
    op: Literal["set_mix"] = "set_mix"
    ducking: Ducking


Op = Annotated[Trim | Move | Split | Delete | Insert | SwapSource | SetGain | SetFade | SetGrade | SetMix,
               Field(discriminator="op")]


class OpFailed(ValueError):
    def __init__(self, index: int, message: str, clip: str | None = None):
        super().__init__(message)
        self.index, self.message, self.clip = index, message, clip


def _find(tl: Timeline, clip_id: str, i: int) -> tuple[Track, Clip]:
    hit = tl.find(clip_id)
    if hit is None:
        raise OpFailed(i, f"No clip {clip_id} on the timeline.", clip_id)
    return hit


def _shift_after(track: Track, frame: int, delta: int, *, skip: Clip | None = None) -> None:
    """Move every clip of the track starting at or after `frame` by `delta` frames."""
    if delta == 0:
        return
    for c in track.clips:
        if c is not skip and c.at >= frame:
            c.at += delta
            if c.at < 0:
                raise ValueError("a clip would start before frame 0")


def _new_id(tl: Timeline, base: str) -> str:
    taken = {c.id for _, c in tl.clips()}
    n = 2
    while f"{base}.{n}" in taken:
        n += 1
    return f"{base}.{n}"[:64]


def _apply(tl: Timeline, op: Any, i: int) -> None:
    if isinstance(op, Trim):
        track, c = _find(tl, op.clip, i)
        new_in = c.src_in if op.src_in is None else op.src_in
        new_out = c.src_out if op.src_out is None else op.src_out
        if new_out <= new_in:
            raise OpFailed(i, f"Trim of {c.id} leaves no frames.", c.id)
        old_end = c.end
        head = new_in - c.src_in
        if op.ripple:
            c.src_in, c.src_out = new_in, new_out
            _shift_after(track, old_end, c.end - old_end, skip=c)
        else:
            c.at += head
            if c.at < 0:
                raise OpFailed(i, f"Trim of {c.id} would start it before frame 0.", c.id)
            c.src_in, c.src_out = new_in, new_out
    elif isinstance(op, Move):
        track, c = _find(tl, op.clip, i)
        if op.at is not None:
            c.at = op.at
            return
        t2, target = _find(tl, op.before_clip, i)
        if t2 is not track:
            raise OpFailed(i, f"{c.id} and {target.id} are on different tracks.", c.id)
        if target is c:
            return
        length = c.length
        _shift_after(track, c.end, -length, skip=c)  # close the gap it leaves
        dest = target.at
        _shift_after(track, dest, length, skip=c)  # make room in front of the target
        c.at = dest
    elif isinstance(op, Split):
        track, c = _find(tl, op.clip, i)
        if not c.at < op.frame < c.end:
            raise OpFailed(i, f"Frame {op.frame} is not inside {c.id} ({c.at}–{c.end}).", c.id)
        cut = c.src_in + (op.frame - c.at)
        second = c.model_copy(deep=True)
        second.id = op.new_id or _new_id(tl, c.id)
        if tl.find(second.id):
            raise OpFailed(i, f"Clip id {second.id} is taken.", second.id)
        second.src_in, second.at, second.fade_in = cut, op.frame, 0
        c.src_out, c.fade_out = cut, 0
        track.clips.append(second)
    elif isinstance(op, Delete):
        track, c = _find(tl, op.clip, i)
        track.clips.remove(c)
        if op.ripple:
            _shift_after(track, c.end, -c.length)
    elif isinstance(op, Insert):
        track = next((t for t in tl.tracks if t.id == op.track), None)
        if track is None:
            raise OpFailed(i, f"No track {op.track}.")
        if op.src_out <= op.src_in:
            raise OpFailed(i, "An inserted clip needs at least one frame.")
        cid = op.id or _new_id(tl, "c")
        if tl.find(cid):
            raise OpFailed(i, f"Clip id {cid} is taken.", cid)
        c = Clip(id=cid, shot_id=op.shot_id, source=op.source, src_in=op.src_in, src_out=op.src_out, at=0,
                 text=op.text)
        if op.at is not None:
            c.at = op.at
        else:
            t2, target = _find(tl, op.before_clip, i)
            if t2 is not track:
                raise OpFailed(i, f"{target.id} is not on track {track.id}.", target.id)
            c.at = target.at
            _shift_after(track, target.at, c.length)
        track.clips.append(c)
    elif isinstance(op, SwapSource):
        _, c = _find(tl, op.clip, i)
        old = c.source
        c.source = op.source
        c.alternates = [a for a in c.alternates if a != op.source]
        if op.keep_alternate and old != op.source and old not in c.alternates:
            c.alternates.insert(0, old)
        c.alternates = c.alternates[:8]
    elif isinstance(op, SetGain):
        if op.clip is not None:
            _, c = _find(tl, op.clip, i)
            c.gain_db = op.db
        else:
            track = next((t for t in tl.tracks if t.id == op.track), None)
            if track is None:
                raise OpFailed(i, f"No track {op.track}.")
            track.gain_db = op.db
    elif isinstance(op, SetFade):
        _, c = _find(tl, op.clip, i)
        if op.in_ is not None:
            c.fade_in = op.in_
        if op.out is not None:
            c.fade_out = op.out
    elif isinstance(op, SetGrade):
        _, c = _find(tl, op.clip, i)
        c.grade = None if op.grade is None or op.grade.is_neutral() else op.grade
    elif isinstance(op, SetMix):
        tl.mix.ducking = op.ducking
    else:  # pragma: no cover - the union is closed
        raise OpFailed(i, f"Unknown operation {op!r}.")


def apply(tl: Timeline, ops: list[Any]) -> Timeline:
    """A new document with `ops` applied in order; `tl` is not touched. OpFailed names the op and clip."""
    out = tl.model_copy(deep=True)
    for i, op in enumerate(ops):
        try:
            _apply(out, op, i)
        except OpFailed:
            raise
        except ValueError as e:
            raise OpFailed(i, f"Operation {i + 1} ({op.op}): {e}", getattr(op, "clip", None)) from None
    return out
