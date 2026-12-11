# SPDX-License-Identifier: AGPL-3.0-or-later
"""How hard a shot is to generate: a weighted sum of named factors, clipped to 1, and a band.

Pure: `score(ShotFacts)` knows nothing of the database. `facts_for()` in studio.preproduction.shotlist
gathers the inputs from the shot and its beat (dialogue, characters in the scene, tracked cast).

The weights are a table so learning-loop can tune them from approval data. A factor that scales with a
count (people, tracked faces) gives half its weight for one and all of it for two or more.
"""
from __future__ import annotations

import dataclasses
import re

WEIGHTS: dict[str, float] = {
    "faces": 0.25,           # people in frame
    "tracked_faces": 0.15,   # faces that must be recognised across shots
    "move": 0.15,            # the camera moves
    "subject_motion": 0.15,  # the subject moves through the frame
    "long": 0.1,             # longer than LONG_SECONDS
    "dialogue": 0.15,        # someone speaks on screen
    "hands_props": 0.1,      # hands handle an object
    "wide_faces": 0.1,       # small faces in a wide frame
    "weather_fx": 0.1,       # rain, smoke, fire and other effects
}
LABELS = {
    "faces": "people in frame", "tracked_faces": "tracked faces", "move": "camera move",
    "subject_motion": "subject motion", "long": "long shot (over 5 s)", "dialogue": "dialogue on screen",
    "hands_props": "hands or props", "wide_faces": "small faces in a wide", "weather_fx": "weather or effects",
}
LONG_SECONDS = 5
BANDS = ((0.35, "simple"), (0.65, "medium"))  # below the bound; anything else is hard

STATIC_MOVES = {"", "static", "locked", "locked off", "locked-off", "lockoff", "fixed", "tripod", "none",
                "still", "no move", "hold"}
WIDE_SIZES = re.compile(r"\b(wide|ws|ews|ls|els|long shot|establishing|full shot|fs)\b", re.I)
_SUBJECT_MOTION = re.compile(
    r"\b(walk|run|ran|turn|jump|fall|fell|danc|climb|rush|spin|crawl|rides?|riding|drives?|driving|swim|"
    r"fight|chas|stumbl|leap|sprint|race|racing|step|steps|stride|wander|pace|paces|pacing|kneel|rise|"
    r"rises|stand|stands|sits? down|lunges?|dives?|flee|enters?|exits?|crosses|approach)\w*", re.I)
_HANDS = re.compile(
    r"\b(hand|hands|holds?|holding|grab|grip|lift|pick|pour|writ|wrote|typ|types|opens?|opening|clos|"
    r"carr(?:y|ies|ying)|hands? over|cuts?|cutting|sew|knit|strik|light(?:s|ing)? (?:the|a)|tie|ties|"
    r"unwrap|wrap|reach|touch|stroke|plays? (?:the )?\w+|fold|button|shuffl|count)\w*", re.I)
_WEATHER = re.compile(
    r"\b(rain|snow|fog|smoke|fire|flame|storm|wind|dust|explo|spark|mist|lightning|steam|splash|hail|"
    r"blizzard|ash|embers?|flood|waves?|haze|sleet)\w*", re.I)
_SPEECH = re.compile(r"\b(says?|said|speaks?|speaking|whisper|shout|yell|talk|sing|sings|singing|asks?|"
                     r"answers?|repl(?:y|ies)|calls? out|mutter|murmur)\w*|[\"“”]", re.I)
_PERSON = re.compile(r"\b(she|he|they|her|him|man|woman|boy|girl|child|kid|person|figure|someone|people|"
                     r"crowd|miner|worker|mother|father|mom|dad)\b", re.I)


_NAME_STOP = {"old", "young", "little", "big", "mr", "mrs", "ms", "dr", "the"}


@dataclasses.dataclass(frozen=True)
class ShotFacts:
    size: str = ""
    move: str = ""
    seconds: float = 3
    action: str = ""
    prompts: str = ""        # keyframe and motion prompts, read for effects and handling
    people: int = 0          # characters in frame
    tracked_faces: int = 0   # of those, how many are tracked cast
    dialogue: bool = False   # the beat has words said on screen


@dataclasses.dataclass(frozen=True)
class Complexity:
    score: float
    band: str
    factors: dict[str, float]  # factor → what it added, only the ones that raised the score


def band(value: float) -> str:
    for bound, name in BANDS:
        if value < bound:
            return name
    return "hard"


def is_static(move: str | None) -> bool:
    return (move or "").strip().lower().rstrip(".") in STATIC_MOVES


def _scaled(n: int) -> float:
    return 0.0 if n <= 0 else 0.5 if n == 1 else 1.0


def factor_levels(f: ShotFacts) -> dict[str, float]:
    """How much of each factor's weight applies (0..1)."""
    text = f"{f.action} {f.prompts}"
    return {
        "faces": _scaled(f.people),
        "tracked_faces": _scaled(f.tracked_faces),
        "move": 0.0 if is_static(f.move) else 1.0,
        "subject_motion": 1.0 if _SUBJECT_MOTION.search(f.action or "") else 0.0,
        "long": 1.0 if f.seconds > LONG_SECONDS else 0.0,
        "dialogue": 1.0 if f.dialogue or _SPEECH.search(f.action or "") else 0.0,
        "hands_props": 1.0 if _HANDS.search(f.action or "") else 0.0,
        "wide_faces": 1.0 if f.people > 0 and WIDE_SIZES.search(f.size or "") else 0.0,
        "weather_fx": 1.0 if _WEATHER.search(text) else 0.0,
    }


def score(f: ShotFacts, weights: dict[str, float] | None = None) -> Complexity:
    weights = weights or WEIGHTS
    raised = {k: round(weights[k] * lvl, 4) for k, lvl in factor_levels(f).items() if lvl and weights.get(k)}
    total = round(min(1.0, sum(raised.values())), 4)
    return Complexity(score=total, band=band(total), factors=raised)


def people_named(text: str, names: list[str]) -> list[str]:
    """Which of `names` appear in `text` (whole words, case-insensitive)."""
    out = []
    for n in names:
        words = n.split()
        forms = {n} | {w for w in words[:1] + words[-1:] if w.lower().rstrip(".") not in _NAME_STOP}
        if any(re.search(rf"\b{re.escape(x)}\b", text or "", re.I) for x in forms if len(x) > 1):
            out.append(n)
    return out


def mentions_a_person(text: str) -> bool:
    return bool(_PERSON.search(text or ""))
