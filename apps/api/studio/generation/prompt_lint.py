# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prompt lint from the house lessons (craft/house-lessons.md, "Prompt writing" and "People and performance").

Warnings only: nothing is blocked. Each warning names the rule, the words that tripped it, where they sit
and what to write instead.

- negation: models keep what a negation names ("hard hat off" kept the hat; "bareheaded" worked).
- brand: camera and lens brand names turn up in frame as objects and lettering.
- gaze: nobody looks into the lens; name what each person looks at instead.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from typing import Any

NEGATION = re.compile(
    r"\b(?:no|not|never|none|nothing|nobody|neither|nor|without|remove[sd]?|removing|"
    r"\w+n't|off(?![- ](?:frame|screen|camera)\b))\b", re.I)
NEGATION_HINT = "Describe what should be seen instead (\"bareheaded\", not \"hard hat off\")."

# Camera bodies, cinema cameras, lens makers and film stocks that show up as logos when named.
BRANDS = (
    "ARRI", "Alexa", "Angenieux", "Angénieux", "Blackmagic", "Bolex", "Canon", "Cooke", "DJI", "Fujifilm",
    "Fujinon", "GoPro", "Hasselblad", "Helios", "Insta360", "Kodak", "Leica", "Lumix", "Mamiya", "Nikon",
    "Nikkor", "Olympus", "Panavision", "Panasonic", "Pentax", "Phase One", "Portra", "RED Komodo",
    "RED Monstro", "RED V-Raptor", "Rokinon", "Samyang", "Sigma", "Sony", "Tamron", "Voigtlander",
    "Voigtländer", "Zeiss",
)
BRAND = re.compile(r"\b(?:" + "|".join(re.escape(b) for b in sorted(BRANDS, key=len, reverse=True)) + r")\b", re.I)
BRAND_HINT = "Leave the brand out and describe the look (field of view, depth of field, grain)."

_TARGET = r"(?:the\s+)?(?:camera|lens|viewer|audience)\b"
GAZE = re.compile(
    r"\b(?:look\w*|star\w*|gaz\w*|glanc\w*|peer\w*|eyes|smil\w*|point\w*)\b[^.,;:]{0,24}?"
    r"\b(?:at|into|to|toward|towards)\s+" + _TARGET
    + r"|\beye[- ]contact\b(?:\s+with\s+" + _TARGET + r")?"
    + r"|\bto\s+camera\b|\bbreaks?\s+the\s+fourth\s+wall\b", re.I)
GAZE_HINT = "Nobody looks into the lens: name what the person looks at (a person, an object, off-frame left)."

RULES = (("negation", NEGATION, NEGATION_HINT), ("brand", BRAND, BRAND_HINT), ("gaze", GAZE, GAZE_HINT))


@dataclasses.dataclass(frozen=True)
class Warning:
    code: str
    text: str            # the words that tripped the rule, as written
    message: str
    part: int | None     # index into the prompt parts, when linted by part
    source_kind: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def lint_text(text: str, *, part: int | None = None, source_kind: str | None = None) -> list[Warning]:
    out: list[Warning] = []
    for code, rx, hint in RULES:
        seen: set[str] = set()
        for m in rx.finditer(text):
            words = m.group(0).strip()
            if words.lower() in seen:
                continue
            seen.add(words.lower())
            out.append(Warning(code, words, f"{_label(code)} \"{words}\". {hint}", part, source_kind))
    return out


def lint(parts: Sequence[Any]) -> list[Warning]:
    """Lint each prompt part (anything with `.text` and `.source_kind`), keeping where each warning sits."""
    out: list[Warning] = []
    for i, p in enumerate(parts):
        out.extend(lint_text(p.text, part=i, source_kind=p.source_kind))
    return out


def _label(code: str) -> str:
    return {"negation": "Negation", "brand": "Camera or lens brand", "gaze": "Looking at the camera"}[code]
