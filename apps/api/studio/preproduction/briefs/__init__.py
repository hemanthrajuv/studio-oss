# SPDX-License-Identifier: AGPL-3.0-or-later
"""The breakdown brief, its output schema and its Markdown rendering, ported from
prototype/server/briefs.py (`BEAT`, `BREAKDOWN_SCHEMA`, `breakdown()`, `breakdown_md()`).

Two additions to the prototype: scenes and beats carry `script_lines` ([first, last] line numbers of
the script version the breakdown is based on) and cast, locations and props carry `first_line`, so
every element links back to its source; the model is given the script with numbered lines to make
that possible. Brief texts live in Markdown files beside this module (same format as the writing
briefs: front matter with id and version, named parts after `-- <name> --` lines).
"""
from __future__ import annotations

import copy
import functools
import json
import pathlib
from collections.abc import Sequence

from studio.config import REPO_ROOT
from studio.writing import briefs as writing_briefs
from studio.writing import prompts as writing_prompts
from studio.writing.prompts import Film, Prompt

DIR = pathlib.Path(__file__).resolve().parent
LESSONS = REPO_ROOT / "craft" / "house-lessons.md"

_LINES = {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 2, "maxItems": 2,
          "description": "[first, last] line numbers of the numbered script this is drawn from"}
_FIRST = {"type": "integer", "minimum": 1,
          "description": "line number of the numbered script where it first appears"}

BEAT = {"type": "object", "additionalProperties": False,
        "required": ["id", "shown", "said", "music", "conveys", "moves_forward",
                     "iconic_frame", "seconds", "script_lines"],
        "properties": {
            "id": {"type": "string", "description": "scene number + letter, e.g. 3B"},
            "shown": {"type": "string", "description": "what is on screen — images, not explanations"},
            "said": {"type": "string", "description": "exact dialogue/VO in this beat, or empty"},
            "music": {"type": "string", "description": "cue and prominence (foreground/under/silent)"},
            "conveys": {"type": "string", "description": "what the viewer feels/learns"},
            "moves_forward": {"type": "string", "description": "how the story advances"},
            "iconic_frame": {"type": "string", "description": "the single frame that holds this beat"},
            "seconds": {"type": "number"},
            "script_lines": _LINES}}

BREAKDOWN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["logline", "acts", "cast", "locations", "props", "budgets", "audit"],
    "properties": {
        "logline": {"type": "string"},
        "acts": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "title", "purpose", "scenes"],
            "properties": {
                "id": {"type": "string"}, "title": {"type": "string"},
                "purpose": {"type": "string"},
                "scenes": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["id", "heading", "int_ext", "time", "location", "title",
                                 "summary", "characters", "beats", "script_lines"],
                    "properties": {
                        "id": {"type": "string", "description": "scene number, '1', '2'…"},
                        "heading": {"type": "string"},
                        "int_ext": {"type": "string", "enum": ["INT", "EXT", "INT/EXT"]},
                        "time": {"type": "string"},
                        "location": {"type": "string"},
                        "title": {"type": "string", "description": "2–5 word name"},
                        "summary": {"type": "string"},
                        "characters": {"type": "array", "items": {"type": "string"}},
                        "beats": {"type": "array", "items": BEAT},
                        "script_lines": _LINES}}}}}},
        "cast": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "role", "tracked", "description", "first_line"],
            "properties": {"name": {"type": "string"}, "role": {"type": "string"},
                           "tracked": {"type": "boolean",
                                       "description": "face must be recognised across scenes"},
                           "description": {"type": "string"},
                           "first_line": _FIRST}}},
        "locations": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "description", "first_line"],
            "properties": {"name": {"type": "string"}, "description": {"type": "string"},
                           "first_line": _FIRST}}},
        "props": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "why", "first_line"],
            "properties": {"name": {"type": "string"},
                           "why": {"type": "string", "description": "what it carries in the story"},
                           "first_line": _FIRST}}},
        "budgets": {"type": "object", "additionalProperties": False,
                    "required": ["runtime_seconds", "tracked_faces", "vo_share_percent",
                                 "thesis_lines", "longest_despair_chain", "notes"],
                    "properties": {"runtime_seconds": {"type": "number"},
                                   "tracked_faces": {"type": "integer"},
                                   "vo_share_percent": {"type": "number"},
                                   "thesis_lines": {"type": "integer"},
                                   "longest_despair_chain": {"type": "integer"},
                                   "notes": {"type": "string"}}},
        "audit": {"type": "array", "items": {"type": "string"},
                  "description": "problems found while breaking down: redundant beats, VO "
                                 "the image already says, budget overruns"}}}


@functools.cache
def get(brief_id: str) -> writing_briefs.Brief:
    path = DIR / f"{brief_id}.md"
    if not path.is_file():
        raise FileNotFoundError(f"no brief file {path}")
    brief = writing_briefs.parse(path.read_text(), path.name)
    if brief.id != brief_id:
        raise ValueError(f"{path.name} declares id {brief.id!r}")
    return brief


def schema() -> dict:
    """A copy of the output schema (callers may not mutate the shared one)."""
    return copy.deepcopy(BREAKDOWN_SCHEMA)


def house_lessons() -> str:
    try:
        return LESSONS.read_text()
    except OSError:
        return ""


def numbered(script_text: str) -> str:
    """The script with a line number before every line, the numbers `script_lines` refer to."""
    lines = script_text.splitlines()
    width = len(str(len(lines))) if lines else 1
    return "\n".join(f"{i:>{width}}| {line}" for i, line in enumerate(lines, 1))


def line_count(script_text: str) -> int:
    return len(script_text.splitlines())


def system(film: Film, lessons: str | None = None, refs=None) -> str:
    """House rules, standing brief, kept facts and gates (shared with the writing stages), then the
    breakdown craft notes when a pack provides them and the house lessons."""
    refs = refs if refs is not None else writing_prompts._Refs()
    parts = [writing_prompts.system("breakdown", film, refs)]
    sysb = writing_briefs.get("system")
    for name, text in film.craft.get("breakdown", []):
        parts.append(sysb.text("craft", name=name, text=text.strip()))
    lessons = house_lessons() if lessons is None else lessons
    if lessons.strip():
        parts.append(refs.use(get("breakdown")).text("lessons", text=lessons.strip()))
    return "\n\n---\n\n".join(parts)


def breakdown(film: Film, script_text: str, prev_data: dict | None = None,
              notes: Sequence[str] = (), lessons: str | None = None) -> Prompt:
    """The breakdown task: the approved script (numbered), the previous breakdown and its open notes
    when this is a re-run, and the ported instruction."""
    refs = writing_prompts._Refs()
    sys = system(film, lessons, refs)
    b = refs.use(get("breakdown"))
    task = [*writing_prompts.film_context(film, refs),  # untrusted project material (agent-security 2.3)
            writing_prompts._untrusted("approved_script", numbered(script_text))]
    if prev_data:
        task.append(writing_prompts._untrusted("previous_breakdown", json.dumps(prev_data, indent=1)))
        task.append(writing_prompts._notes(notes, refs) or b.text("no_notes"))
    task.append(b.text())
    task.append(b.text("lines"))
    return Prompt(sys, writing_prompts._task(task), list(refs))


def breakdown_md(data: dict, title: str) -> str:
    out = [f"# Breakdown — {title}", "", f"_{data.get('logline', '')}_", ""]
    b = data.get("budgets", {})
    out += ["## Budgets", "",
            f"- Runtime: {b.get('runtime_seconds', 0) / 60:.1f} min",
            f"- Tracked faces: {b.get('tracked_faces')}",
            f"- VO share: {b.get('vo_share_percent')}%",
            f"- Thesis lines: {b.get('thesis_lines')}",
            f"- Longest despair chain: {b.get('longest_despair_chain')}",
            f"- {b.get('notes', '')}", ""]
    for act in data.get("acts", []):
        out += [f"## Act {act['id']} — {act['title']}", "", act.get("purpose", ""), ""]
        for sc in act.get("scenes", []):
            out += [f"### {sc['id']}. {sc['heading']} — {sc['title']}", "", sc["summary"], "",
                    "| Beat | Shown | Said | Music | Conveys | Moves forward | Iconic frame | s |",
                    "|---|---|---|---|---|---|---|---|"]
            for bt in sc.get("beats", []):
                cells = [bt.get(k, "") for k in ("id", "shown", "said", "music", "conveys",
                                                  "moves_forward", "iconic_frame")]
                cells = [str(c).replace("|", "/").replace("\n", " ") for c in cells]
                out.append("| " + " | ".join(cells) + f" | {bt.get('seconds', '')} |")
            out.append("")
    out += ["## Cast", ""] + [f"- **{c['name']}** — {c['role']}. {c['description']}"
                              for c in data.get("cast", [])]
    out += ["", "## Locations", ""] + [f"- **{l['name']}** — {l['description']}"
                                       for l in data.get("locations", [])]
    out += ["", "## Props", ""] + [f"- **{p['name']}** — {p['why']}" for p in data.get("props", [])]
    out += ["", "## Audit", ""] + [f"- {a}" for a in data.get("audit", [])]
    return "\n".join(out) + "\n"
