# SPDX-License-Identifier: AGPL-3.0-or-later
"""One action per shot: a heuristic that warns when a shot's action holds more than one, and the split
of an action into one-action pieces.

It only warns (design: an LLM check per edit would cost a call per keystroke). Two actions are read
where the text has more than one sentence, or two verb phrases joined by "and then", "then", "while"
or ";". A plain "and" is left alone ("Nell and Tom walk in" is one action).
"""
from __future__ import annotations

import re

# joiners, most specific first; the clause before one must keep at least two words to count
_JOINERS = re.compile(r"\s*;\s*|,?\s+and then\s+|,?\s+then\s+|,?\s+while\s+|,\s*as\s+", re.I)
_SENTENCE = re.compile(r"(?<!\b[A-Z])(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bSt)[.!?]+\s+(?=[A-Z\"“])")
_PRONOUNS = {"he", "she", "they", "it", "we", "i", "you"}
_DETERMINERS = {"the", "a", "an", "his", "her", "their", "its", "this", "that", "these", "those", "my",
                "our", "your", "some", "one", "two", "all", "every", "no"}
_LEADING_THEN = re.compile(r"^(?:and\s+)?then\s+", re.I)


def _words(s: str) -> int:
    return len(re.findall(r"[\w'’-]+", s))


def _split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENTENCE.split(text.strip()) if p.strip()]


def _split_joined(sentence: str) -> list[str]:
    parts = [p.strip(" ,") for p in _JOINERS.split(sentence)]
    parts = [p for p in parts if p]
    if len(parts) < 2 or _words(parts[0]) < 2:
        return [sentence.strip()]
    return parts


def _subject(clause: str) -> str | None:
    """The subject to lend a following verb phrase: a leading name ("Nell", "Old Tom") or pronoun."""
    words = clause.split()
    if not words:
        return None
    if words[0].lower() in _PRONOUNS:
        return words[0]
    names = []
    for w in words:
        if w[:1].isupper():
            names.append(w)
        else:
            break
    return " ".join(names) or None


def _sentence_case(s: str) -> str:
    s = s.strip()
    return s[:1].upper() + s[1:] if s else s


def actions(text: str | None) -> list[str]:
    """The separate actions in a shot's action text (one item when it is a single action)."""
    text = (text or "").strip()
    if not text:
        return []
    out: list[str] = []
    for sentence in _split_sentences(text):
        parts = _split_joined(_LEADING_THEN.sub("", sentence))
        subject = _subject(parts[0])
        for i, p in enumerate(parts):
            first = p.split()[0].lower()
            if i > 0 and subject and p[:1].islower() and first not in _PRONOUNS | _DETERMINERS:
                p = f"{subject} {p}"
            out.append(_sentence_case(p.rstrip(".")))
    return out


def has_several(text: str | None) -> bool:
    return len(actions(text)) > 1


def warning(text: str | None) -> str | None:
    """The warning shown on a shot, or None."""
    acts = actions(text)
    if len(acts) < 2:
        return None
    return f"This shot holds {len(acts)} actions; a shot should hold one. Split it into {len(acts)} shots."


def divide_seconds(seconds: float, n: int) -> list[float]:
    """Split a length into n parts, in tenths of a second, that add back up to the whole."""
    tenths = round(seconds * 10)
    base, extra = divmod(tenths, n)
    parts = [base + (1 if i < extra else 0) for i in range(n)]
    if any(p <= 0 for p in parts):
        raise ValueError("the shot is too short to split")
    return [p / 10 for p in parts]
