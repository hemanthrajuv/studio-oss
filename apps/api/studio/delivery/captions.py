# SPDX-License-Identifier: AGPL-3.0-or-later
"""Captions from voice clips (delivery spec, "Captions"; design, "Delivery").

A caption line is a voice clip's place on the timeline and its words: the clip's own `text` when the editor
set one, else the voice line it was spoken from. Adjacent pieces of one line (a split clip) become one caption,
so each line appears once. Times come from frames (`frame * den / num` seconds), written to the millisecond.
Caption text is user text: it only ever goes into these files, never into an ffmpeg graph, and is cleaned
so it cannot start a new cue (no blank lines, no `-->`).
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DB

from studio.edit import doc

MAX_LINES = 2000


class Caption(BaseModel):
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=500)


def clean(text: str) -> str:
    t = text.replace("\r", "").replace("-->", "→")
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    return t


def from_timeline(db: DB, tl: doc.Timeline) -> list[Caption]:
    from studio.takes.models import AudioClip, VoiceLine
    rows: list[tuple[int, int, str, str]] = []  # start, end, text, source key
    for t in tl.tracks:
        if t.kind != "voice":
            continue
        for c in doc.ordered(t):
            text = c.text
            if not text and c.source.type == "audio_clip":
                a = db.get(AudioClip, c.source.clip_id)
                line = db.get(VoiceLine, a.line_id) if a is not None and a.line_id else None
                text = line.text if line is not None else None
            text = clean(text or "")
            if not text:
                continue
            key = doc.source_key(c.source)
            if rows and rows[-1][2] == text and rows[-1][3] == key and rows[-1][1] == c.at:
                rows[-1] = (rows[-1][0], c.end, text, key)  # a split clip: one caption
                continue
            rows.append((c.at, c.end, text, key))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [Caption(start_frame=a, end_frame=b, text=t) for a, b, t, _ in rows]


def stored(captions: list[dict[str, Any]] | None) -> list[Caption] | None:
    return None if captions is None else [Caption.model_validate(c) for c in captions]


def _ms(frame: int, fps: tuple[int, int]) -> int:
    return int(round(Fraction(frame * fps[1], fps[0]) * 1000))


def _stamp(ms: int, sep: str) -> str:
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def srt(lines: list[Caption], fps: tuple[int, int]) -> str:
    blocks = [f"{i}\n{_stamp(_ms(c.start_frame, fps), ',')} --> {_stamp(_ms(c.end_frame, fps), ',')}\n{clean(c.text)}\n"
              for i, c in enumerate(lines, 1)]
    return "\n".join(blocks)


def vtt(lines: list[Caption], fps: tuple[int, int]) -> str:
    blocks = [f"{_stamp(_ms(c.start_frame, fps), '.')} --> {_stamp(_ms(c.end_frame, fps), '.')}\n{clean(c.text)}\n"
              for c in lines]
    return "WEBVTT\n\n" + "\n".join(blocks)
