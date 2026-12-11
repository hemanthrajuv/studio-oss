# SPDX-License-Identifier: AGPL-3.0-or-later
"""Find a critique note's quote in the script version it is about.

Both texts are normalised first: curly quotes and apostrophes become straight, ellipsis characters
become "...", dashes keep their meaning but not their width (– — become -), and every run of
whitespace (line breaks included) becomes one space. Then:
  1. the whole quote (without surrounding quote marks or ellipses) as an exact substring;
  2. otherwise its sentences of 20+ characters, longest first, each as an exact substring.
A hit maps back to 1-based line numbers of the original text. Nothing found: not located (the note
is kept and listed as "not located", never dropped).
"""
from __future__ import annotations

import dataclasses
import re

MIN_SENTENCE = 20

_CHARS = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "–": "-", "—": "-", "−": "-", " ": " ",
}


@dataclasses.dataclass(frozen=True)
class Anchor:
    located: bool
    line_from: int | None = None
    line_to: int | None = None
    start: int | None = None   # offsets in the original text, end exclusive
    end: int | None = None
    matched: str = ""          # "exact" | "sentence" | ""


def _normalise(text: str) -> tuple[str, list[int]]:
    """(normalised text, for each of its characters the offset in `text` it came from)."""
    out: list[str] = []
    where: list[int] = []
    in_space = False
    for i, ch in enumerate(text):
        if ch == "…":
            for c in "...":
                out.append(c)
                where.append(i)
            in_space = False
            continue
        ch = _CHARS.get(ch, ch)
        if ch.isspace():
            if not in_space and out:
                out.append(" ")
                where.append(i)
            in_space = True
            continue
        in_space = False
        out.append(ch)
        where.append(i)
    if out and out[-1] == " ":
        out.pop()
        where.pop()
    return "".join(out), where


def _clean_quote(q: str) -> str:
    q, _ = _normalise(q)
    q = q.strip()
    # surrounding quote marks and leading/trailing ellipses are the critic's, not the script's
    for _ in range(3):
        q = re.sub(r'^(\.\.\.|["\'])\s*', "", q)
        q = re.sub(r'\s*(\.\.\.|["\'])$', "", q)
    return q.strip()


def _sentences(q: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\s+/\s+|\.\.\.\s*", q)
    return sorted({p.strip(" \"'") for p in parts if len(p.strip(" \"'")) >= MIN_SENTENCE},
                  key=lambda s: (-len(s), s))


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def locate(body: str, quote: str | None) -> Anchor:
    """Where `quote` is in `body`, or Anchor(located=False)."""
    q = _clean_quote(quote or "")
    if len(q) < 2:
        return Anchor(False)
    norm, where = _normalise(body)
    for candidate, how in [(q, "exact")] + [(s, "sentence") for s in _sentences(q) if s != q]:
        i = norm.find(candidate)
        if i < 0:
            continue
        start = where[i]
        end = where[i + len(candidate) - 1] + 1
        return Anchor(True, _line_of(body, start), _line_of(body, end - 1), start, end, how)
    return Anchor(False)
