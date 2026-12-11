# SPDX-License-Identifier: AGPL-3.0-or-later
"""The object-scene prompt's variables, and its offline eval set.

`variables(meta)` turns a GenEval-style object list (`include: [{class, count, color?, position?}]`) into the
library prompt `image.object-scene`'s variables (style, subject, count, colour, position). The GenEval adapter
uses it for benchmark items, and the shipped eval set `object-scene` is written with it from twelve scenes of
our own (none is a GenEval prompt), so the eval measures the same prompt the benchmark runs.

    uv run --project apps/api python -m bench.object_scene add      # append the set and cases the library lacks
"""
from __future__ import annotations

import sys
import uuid
from typing import Any

SET = "object-scene"
PROMPT_KEY = "image.object-scene"
RUBRIC_KEY = "object-scene-basics"
STYLE = "Photograph in soft daylight, sharp focus"
NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
IRREGULAR = {"person": "people", "mouse": "mice", "knife": "knives", "sheep": "sheep", "skis": "skis",
             "scissors": "scissors", "wine glass": "wine glasses"}
RELATIONS = {"left of": "to the left of", "right of": "to the right of", "above": "above", "below": "below"}


def plural(noun: str) -> str:
    if noun in IRREGULAR:
        return IRREGULAR[noun]
    if noun.endswith(("s", "x", "ch", "sh")):
        return noun + "es"
    if noun.endswith("y") and noun[-2:-1] not in "aeiou":
        return noun[:-1] + "ies"
    return noun + "s"


def article(phrase: str) -> str:
    return ("an " if phrase[:1].lower() in "aeiou" else "a ") + phrase


def _number(n: int) -> str:
    return NUMBERS[n] if 0 <= n < len(NUMBERS) else str(n)


def _named(o: dict[str, Any], *, colour: bool = True) -> str:
    """'a red bench', 'three oranges'."""
    base = f"{o['color']} {o['class']}" if colour and o.get("color") else o["class"]
    n = int(o.get("count", 1))
    if n == 1:
        return article(base)
    word = f"{o['color']} {plural(o['class'])}" if colour and o.get("color") else plural(o["class"])
    return f"{_number(n)} {word}"


def describe(include: list[dict[str, Any]]) -> str:
    """The scene in GenEval's own wording: 'a photo of a dog right of a teddy bear'."""
    rel = [o for o in include if o.get("position")]
    if rel:
        o = rel[0]
        relation, index = o["position"]
        return f"a photo of {_named(o)} {relation} {_named(include[index])}"
    return "a photo of " + " and ".join(_named(o) for o in include)


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def variables(meta: dict[str, Any], subject: str | None = None) -> dict[str, str]:
    """The prompt's variables for one scene. Every variable is always filled: a scene with no colour or position
    asks for natural colours and every object in frame."""
    include = list(meta.get("include") or [])
    if not include:
        raise ValueError("an object scene needs at least one object")
    text = subject or meta.get("prompt") or describe(include)
    counts = [f"exactly {_number(int(o.get('count', 1)))} {o['class'] if int(o.get('count', 1)) == 1 else plural(o['class'])}"
              for o in include]
    colours = [f"the {o['class']} {'is' if int(o.get('count', 1)) == 1 else 'are'} {o['color']}"
               if int(o.get("count", 1)) == 1 else f"the {plural(o['class'])} are {o['color']}"
               for o in include if o.get("color")]
    positions = []
    for o in include:
        if o.get("position"):
            relation, index = o["position"]
            positions.append(f"The {o['class']} is {RELATIONS.get(relation, relation)} the "
                             f"{include[index]['class']}, as the viewer sees it")
    return {"style": STYLE,
            "subject": text[:1].upper() + text[1:],
            "count": (_join(counts) + ", no more and no fewer")[:1].upper() + (_join(counts) + ", no more and no fewer")[1:],
            "colour": (_join(colours)[:1].upper() + _join(colours)[1:]) if colours
            else "Every object keeps its natural colours",
            "position": "; ".join(positions) if positions else "Every object is fully in frame"}


# Twelve scenes of our own across GenEval's six kinds. They use objects outside GenEval's COCO classes, so no
# case is a GenEval prompt (checked against the pinned commit's 553 prompts). Counting and position are
# critical: they are what plain prompts most often miss.
CASES: list[dict[str, Any]] = [
    {"name": "single-teapot", "tag": "single_object", "include": [{"class": "teapot", "count": 1}]},
    {"name": "single-lantern", "tag": "single_object", "include": [{"class": "lantern", "count": 1}]},
    {"name": "two-guitar-lamp", "tag": "two_object",
     "include": [{"class": "guitar", "count": 1}, {"class": "lamp", "count": 1}]},
    {"name": "two-typewriter-pear", "tag": "two_object",
     "include": [{"class": "typewriter", "count": 1}, {"class": "pear", "count": 1}]},
    {"name": "count-three-lemons", "tag": "counting", "include": [{"class": "lemon", "count": 3}],
     "critical": True},
    {"name": "count-four-candles", "tag": "counting", "include": [{"class": "candle", "count": 4}],
     "critical": True},
    {"name": "colour-yellow-tractor", "tag": "colors",
     "include": [{"class": "tractor", "count": 1, "color": "yellow"}]},
    {"name": "colour-pink-bucket", "tag": "colors", "include": [{"class": "bucket", "count": 1, "color": "pink"}]},
    {"name": "position-fox-left-of-barrel", "tag": "position",
     "include": [{"class": "barrel", "count": 1}, {"class": "fox", "count": 1, "position": ["left of", 0]}],
     "critical": True},
    {"name": "position-lamp-above-piano", "tag": "position",
     "include": [{"class": "piano", "count": 1}, {"class": "lamp", "count": 1, "position": ["above", 0]}],
     "critical": True},
    {"name": "attr-red-mug-green-kettle", "tag": "color_attr",
     "include": [{"class": "mug", "count": 1, "color": "red"}, {"class": "kettle", "count": 1, "color": "green"}]},
    {"name": "attr-blue-drum-orange-hat", "tag": "color_attr",
     "include": [{"class": "drum", "count": 1, "color": "blue"}, {"class": "hat", "count": 1, "color": "orange"}]},
]


def case_inputs(case: dict[str, Any], number: int) -> dict[str, Any]:
    meta = {"tag": case["tag"], "include": case["include"]}
    return {"name": case["name"], "tag": case["tag"], "include": case["include"], "variables": variables(meta),
            "seed": 4100 + number, "width": 1024, "height": 1024, "critical": bool(case.get("critical"))}


def add(rows) -> list[str]:
    """Append the set and the cases the library lacks, by name; never edits a row. Returns what was added."""
    from studio.library.imports import now
    from studio.library.schema import jtext
    added = []
    if not any(s["key"] == SET for s in rows["eval_sets"]):
        rows["eval_sets"].append({"key": SET, "title": "Object scenes (count, colour, position)",
                                  "prompt_key": PROMPT_KEY, "rubric_key": RUBRIC_KEY, "description": (
                                      "Twelve object scenes across GenEval's six kinds (single, two objects, "
                                      "counting, colours, position, colour attribution), written for Studio. "
                                      "Variables come from bench.object_scene.variables, as for GenEval items.")})
        added.append(f"eval_sets {SET}")
    import json
    mine = [c for c in rows["eval_cases"] if c["set_key"] == SET]
    have = {json.loads(c["inputs"]).get("name") for c in mine}
    number = max((int(c["number"]) for c in mine), default=0)
    for case in CASES:
        if case["name"] in have:
            continue
        number += 1
        rows["eval_cases"].append({"id": str(uuid.uuid4()), "set_key": SET, "number": number,
                                   "inputs": jtext(case_inputs(case, number)), "expected_verdict": None,
                                   "media": "[]", "note": describe(case["include"]), "created_at": now()})
        added.append(f"eval_cases {SET} #{number} {case['name']}")
    return added


def main(argv: list[str] | None = None) -> int:
    from studio.library import tool
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["add"]:
        print("usage: python -m bench.object_scene add")
        return 2
    rows = tool.load_rows()
    added = add(rows)
    if added:
        tool.save(rows)
    print("\n".join(added) or "nothing to add")
    return 0


if __name__ == "__main__":
    sys.exit(main())
