# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyframe prompt assembly: one prompt built from tagged parts, so every word can name where it came from.

Order (design: "Keyframes"):
  1. the shot's keyframe prompt, or the director's typed override        source_kind shot_plan | typed
  2. for each character in the beat with a held lock: its descriptor,     source_kind lock
     pasted character for character
  3. per character, the outfit: "outfit exactly as in the reference       source_kind house_rule | card
     picture" when a wardrobe reference is attached (house lessons,
     "Wardrobe"), else the card's outfit text when there is one
  4. chosen chips in group order (size, angle, lens, move, light)         source_kind chip

Locked text is never edited. When the wardrobe rule applies and the shot prompt repeats the outfit text
word for word, that phrase is taken out of the shot part (describing garments makes the model invent new
ones); the part records what was removed. Parts are joined with a space, each closed with a full stop
when it does not already end a sentence.
"""
from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Sequence
from typing import Any

from studio.generation import presets, prompt_lint

WARDROBE_RULE = "outfit exactly as in the reference picture"
_ENDS = (".", "!", "?", "…")


@dataclasses.dataclass(frozen=True)
class Part:
    text: str
    source_kind: str               # shot_plan | typed | lock | house_rule | card | chip
    source_ref: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "source_kind": self.source_kind, "source_ref": self.source_ref}


@dataclasses.dataclass(frozen=True)
class Character:
    name: str
    asset_id: uuid.UUID | str | None = None
    lock_id: uuid.UUID | str | None = None
    lock_version: int | None = None
    descriptor: str | None = None        # the held lock's descriptor; None when no lock is held
    outfit: str | None = None            # outfit text from the character card, if any
    wardrobe_reference: bool = False     # a wardrobe reference for this character is on the shot


@dataclasses.dataclass
class Assembled:
    parts: list[Part]
    prompt: str
    typed: str
    warnings: list[prompt_lint.Warning]
    lock_versions: dict[str, Any]
    chips: list[dict[str, Any]]

    def parts_json(self) -> list[dict[str, Any]]:
        return [p.as_dict() for p in self.parts]

    def warnings_json(self) -> list[dict[str, Any]]:
        return [w.as_dict() for w in self.warnings]


def _s(v: Any) -> str | None:
    return None if v is None else str(v)


def _without(text: str, phrase: str) -> tuple[str, bool]:
    """`text` with `phrase` (verbatim) taken out, together with a leading "in"/"wearing" and the commas
    around it: "Nell, in a yellow coat, checks the lamp." becomes "Nell checks the lamp."."""
    phrase = phrase.strip().rstrip(".")
    if not phrase or phrase not in text:
        return text, False
    rx = re.compile(r"(?:,\s*)?(?:\b(?:dressed in|wearing|wears|in)\s+)?" + re.escape(phrase) + r"(?:\s*,)?")
    out = rx.sub("", text)
    out = re.sub(r"\s+([.,;:!?])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,;")
    return out, True


def assemble(*, shot_prompt: str, typed_override: str | None = None, characters: Sequence[Character] = (),
             chips: Sequence[presets.Chip] = (), shot_ref: dict[str, Any] | None = None) -> Assembled:
    overridden = typed_override is not None and bool(typed_override.strip())
    typed = typed_override if overridden else shot_prompt
    base_kind = "typed" if overridden else "shot_plan"
    base_text = typed.strip()
    removed: list[str] = []
    for ch in characters:
        if ch.wardrobe_reference and ch.outfit:
            base_text, cut = _without(base_text, ch.outfit)
            if cut:
                removed.append(ch.outfit.strip())

    parts: list[Part] = []
    if base_text:
        ref = dict(shot_ref or {})
        if removed:
            ref["outfit_removed"] = removed
        parts.append(Part(base_text, base_kind, ref))

    lock_versions: dict[str, Any] = {}
    for ch in characters:
        if ch.descriptor:
            parts.append(Part(ch.descriptor, "lock", {
                "character": ch.name, "asset_id": _s(ch.asset_id), "lock_id": _s(ch.lock_id),
                "version": ch.lock_version}))
            if ch.lock_id is not None:
                lock_versions[str(ch.lock_id)] = {"character": ch.name, "asset_id": _s(ch.asset_id),
                                                  "version": ch.lock_version}
        if ch.wardrobe_reference:
            parts.append(Part(WARDROBE_RULE, "house_rule", {"rule": "wardrobe", "character": ch.name}))
        elif ch.outfit and ch.outfit.strip():
            parts.append(Part(ch.outfit.strip(), "card", {"field": "outfit", "character": ch.name,
                                                          "asset_id": _s(ch.asset_id)}))

    chosen = presets.normalise(list(chips))
    for c in chosen:
        parts.append(Part(c.phrase, "chip", {"pack": c.pack_id, "pack_version": c.pack_version,
                                             "entry": c.entry_id, "group": c.group, "label": c.label}))

    return Assembled(parts=parts, prompt=join(parts), typed=typed, warnings=prompt_lint.lint(parts),
                     lock_versions=lock_versions,
                     chips=[{"pack": c.pack_id, "pack_version": c.pack_version, "entry": c.entry_id,
                             "group": c.group, "label": c.label, "phrase": c.phrase} for c in chosen])


def join(parts: Sequence[Part]) -> str:
    out = []
    for p in parts:
        t = p.text if p.source_kind == "lock" else p.text.strip()  # locked text goes in byte for byte
        if not t.strip():
            continue
        out.append(t if t.rstrip().endswith(_ENDS) else t + ".")
    return " ".join(out)
