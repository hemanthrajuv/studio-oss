# SPDX-License-Identifier: AGPL-3.0-or-later
"""Split a document into the paragraphs that are read aloud, in reading order.

Every client (web player, copilot, MCP) gets the same paragraphs from the server, so authorisation and
splitting are the same everywhere. Each paragraph carries the speech text and the 1-based, inclusive
line range of the source text it came from; the web app tags rendered blocks with their lines and
highlights everything inside the range.

Ported from the prototype's `readingBlocks` (prototype/web/app.js): screenplay shorthand is spelled out
for the voice (INT. -> "Interior."), ALL-CAPS names are softened so the voice says "Mara", not
"M-A-R-A", a character cue is spoken with its dialogue, and tiny pieces are folded into the next one so
the voice does not stutter through headings.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Literal

DocFormat = Literal["markdown", "fountain"]

# Fold a short heading-like piece into the next one, while the two together stay under MERGE_MAX.
MERGE_UNDER = 60
MERGE_MAX = 420
FOLDED_KINDS = {"heading", "scene", "transition", "centered"}


@dataclasses.dataclass
class Paragraph:
    index: int
    text: str          # what is spoken
    line_from: int     # 1-based, inclusive, in the source text
    line_to: int
    kind: str          # scene|action|dialogue|transition|centered|lyric|heading|paragraph|item|row

    def public(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class _Block:
    text: str
    line_from: int
    line_to: int
    kind: str


# --------------------------------------------------------------------------- speech helpers

_CAPS_WORD = re.compile(r"\b([A-Z])([A-Z'’]{1,})\b")


def soften(t: str) -> str:
    """ALL-CAPS words become Capitalised so the voice reads them as words."""
    return _CAPS_WORD.sub(lambda m: m.group(1) + m.group(2).lower(), t)


def say_heading(t: str) -> str:
    t = re.sub(r"^\s*(INT\.?/EXT\.?|I/E\.?)\s*", "Interior, exterior. ", t, flags=re.I)
    t = re.sub(r"^\s*INT\.?\s+", "Interior. ", t, flags=re.I)
    t = re.sub(r"^\s*EXT\.?\s+", "Exterior. ", t, flags=re.I)
    t = re.sub(r"^\s*EST\.?\s+", "Establishing. ", t, flags=re.I)
    t = re.sub(r"\s+[-–—]\s+", ". ", t)
    return soften(t.strip()) + "."


def say_cue(t: str) -> str:
    t = re.sub(r"\(CONT['’]?D\)", "", t, flags=re.I)
    t = re.sub(r"\s*\(V\.?O\.?\)", ", in voiceover", t, flags=re.I)
    t = re.sub(r"\s*\(O\.?S\.?\)", ", off screen", t, flags=re.I)
    t = re.sub(r"\s*\^\s*$", "", t)  # dual-dialogue caret
    return soften(t.strip()) + ":"


# --------------------------------------------------------------------------- Fountain

_SCENE = re.compile(r"^(INT|EXT|EST|INT\.?/EXT|I/E)[.\s]", re.I)
_TRANSITION = re.compile(r"^[A-Z\s]+TO:$")


def _strip_fountain_markup(t: str) -> str:
    t = re.sub(r"\[\[.*?\]\]", "", t)            # notes
    t = re.sub(r"(\*{1,3}|_)(\S.*?\S|\S)\1", r"\2", t)  # emphasis
    return t.strip()


def _is_cue(line: str, next_line: str | None) -> bool:
    s = line.strip()
    if not s or next_line is None or not next_line.strip():
        return False
    if s.startswith("@"):
        return True
    name = re.sub(r"\(.*?\)", "", s).replace("^", "").strip()
    return bool(name) and name == name.upper() and any(c.isalpha() for c in name) and not _SCENE.match(s)


def _fountain_blocks(body: str) -> list[_Block]:
    # Boneyard comments are removed but keep their line breaks, so line numbers stay true.
    body = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), body, flags=re.S)
    body = re.sub(r"\[\[.*?\]\]", lambda m: "\n" * m.group(0).count("\n"), body, flags=re.S)  # notes
    lines = body.split("\n")
    out: list[_Block] = []
    i, n = 0, len(lines)
    prev_blank = True
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if not s:
            prev_blank, i = True, i + 1
            continue
        nxt = lines[i + 1] if i + 1 < n else None
        lineno = i + 1
        if s.startswith(("#", "=")):
            # sections, synopses and page breaks are structure, not read
            i += 1
            continue
        if prev_blank and (s.startswith(".") and not s.startswith("..") or _SCENE.match(s)):
            text = _strip_fountain_markup(s.lstrip(".").split("#")[0])
            if text:
                out.append(_Block(say_heading(text), lineno, lineno, "scene"))
            prev_blank, i = False, i + 1
            continue
        if s.startswith(">") and s.endswith("<"):
            text = soften(_strip_fountain_markup(s[1:-1]))
            if text:
                out.append(_Block(text, lineno, lineno, "centered"))
            prev_blank, i = False, i + 1
            continue
        if prev_blank and (s.startswith(">") or (_TRANSITION.match(s) and (nxt is None or not nxt.strip()))):
            text = soften(_strip_fountain_markup(s.lstrip(">")).rstrip(":"))
            if text:
                out.append(_Block(text + ".", lineno, lineno, "transition"))
            prev_blank, i = False, i + 1
            continue
        if prev_blank and _is_cue(s, nxt) and not s.startswith("!"):
            spoken = say_cue(s.lstrip("@")) + " "
            j = i + 1
            while j < n and lines[j].strip():
                d = lines[j].strip()
                if d.startswith("(") and d.endswith(")"):
                    spoken += d[1:-1].strip() + ", "
                else:
                    spoken += soften(_strip_fountain_markup(d)) + " "
                j += 1
            out.append(_Block(spoken.strip(), lineno, j, "dialogue"))
            prev_blank, i = True, j
            continue
        if s.startswith("~"):
            j = i
            parts = []
            while j < n and lines[j].strip().startswith("~"):
                parts.append(lines[j].strip()[1:].strip())
                j += 1
            text = soften(_strip_fountain_markup(" ".join(parts)))
            if text:
                out.append(_Block(text, lineno, j, "lyric"))
            prev_blank, i = False, j
            continue
        # Action: the run of lines up to the next blank line.
        j = i
        parts = []
        while j < n and lines[j].strip():
            parts.append(lines[j].strip().lstrip("!"))
            j += 1
        text = soften(_strip_fountain_markup(" ".join(parts)))
        if text:
            out.append(_Block(text, lineno, j, "action"))
        prev_blank, i = False, j
    return out


# --------------------------------------------------------------------------- Markdown

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def strip_markdown(t: str) -> str:
    """Inline Markdown removed so it is not spoken."""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)          # images
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)      # links
    t = re.sub(r"<[^>]+>", "", t)                       # html tags
    t = re.sub(r"`([^`]*)`", r"\1", t)                  # code spans
    t = re.sub(r"(\*{1,3}|_{1,3})(\S.*?\S|\S)\1", r"\2", t)  # emphasis
    t = re.sub(r"~~(.*?)~~", r"\1", t)
    t = re.sub(r"^\s*>\s?", "", t)                      # quote markers
    return re.sub(r"\s+", " ", t).strip()


def _markdown_blocks(body: str) -> list[_Block]:
    lines = body.split("\n")
    out: list[_Block] = []
    i, n = 0, len(lines)
    para: list[str] = []
    para_start = 0

    def flush(end: int) -> None:
        nonlocal para
        if para:
            text = strip_markdown(" ".join(para))
            if text:
                out.append(_Block(text, para_start, end, "paragraph"))
        para = []

    while i < n:
        line = lines[i]
        s = line.strip()
        lineno = i + 1
        if _FENCE.match(line):  # code is not read
            flush(lineno - 1)
            j = i + 1
            while j < n and not _FENCE.match(lines[j]):
                j += 1
            i = j + 1
            continue
        if not s or _RULE.match(line):
            flush(lineno - 1)
            i += 1
            continue
        m = _HEADING.match(line)
        if m:
            flush(lineno - 1)
            text = strip_markdown(m.group(1))
            if text:
                out.append(_Block(text, lineno, lineno, "heading"))
            i += 1
            continue
        if s.startswith("|"):
            flush(lineno - 1)
            if not _TABLE_SEP.match(s):
                cells = [strip_markdown(c) for c in s.strip("|").split("|")]
                text = ". ".join(c for c in cells if c)
                if text:
                    out.append(_Block(text, lineno, lineno, "row"))
            i += 1
            continue
        m = _ITEM.match(line)
        if m:
            flush(lineno - 1)
            indent = len(line) - len(line.lstrip())
            parts = [m.group(1)]
            j = i + 1
            # continuation lines (indented, not a new item) belong to this item
            while j < n and lines[j].strip() and not _ITEM.match(lines[j]) \
                    and (len(lines[j]) - len(lines[j].lstrip())) > indent:
                parts.append(lines[j].strip())
                j += 1
            text = strip_markdown(" ".join(parts))
            if text:
                out.append(_Block(text, lineno, j, "item"))
            i = j
            continue
        if not para:
            para_start = lineno
        para.append(s)
        i += 1
    flush(n)
    return out


# --------------------------------------------------------------------------- public

def _merge(blocks: list[_Block]) -> list[_Block]:
    merged: list[_Block] = []
    for b in blocks:
        last = merged[-1] if merged else None
        if last and last.kind in FOLDED_KINDS and len(last.text) < MERGE_UNDER \
                and len(last.text) + len(b.text) < MERGE_MAX:
            last.text += " " + b.text
            last.line_to = max(last.line_to, b.line_to)
            last.kind = b.kind
        else:
            merged.append(dataclasses.replace(b))
    return merged


def split(body: str, fmt: DocFormat) -> list[Paragraph]:
    """The paragraphs of `body` (Markdown or Fountain) in reading order."""
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    blocks = _fountain_blocks(body) if fmt == "fountain" else _markdown_blocks(body)
    return [Paragraph(index=k, text=b.text, line_from=b.line_from, line_to=b.line_to, kind=b.kind)
            for k, b in enumerate(_merge(blocks))]
