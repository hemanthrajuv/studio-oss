# SPDX-License-Identifier: AGPL-3.0-or-later
"""The pre-production card brief, ported from prototype/server/briefs.py (`CARD_SHAPE`, `PROMPT_RULE`,
`card()`), with the structured outputs of scene and music cards.

Texts live in `card.md` beside this module. Two additions to the prototype:
- scene and music cards are answered as data (`SCENE_SCHEMA`: one shot plan per beat; `MUSIC_SCHEMA`:
  a cue sheet) and their readable Markdown is rendered from it (`scene_md`, `music_md`), as the
  breakdown is;
- kept reference pictures go with the call as images (gateway `images=`), so the brief names them as
  Picture 1..n instead of file paths.
Generation prompts are pulled out of every card into `data.prompts` (`prompts_of`).
"""
from __future__ import annotations

import copy
import dataclasses
import re
from collections.abc import Sequence

from studio.preproduction import briefs as pre_briefs
from studio.writing import briefs as writing_briefs
from studio.writing import prompts as writing_prompts
from studio.writing.prompts import Film, Prompt

KINDS = ("character", "location", "prop", "scene", "music")
STRUCTURED = ("scene", "music")
WITH_SCRIPT = ("scene", "music", "character")


def brief() -> writing_briefs.Brief:
    return pre_briefs.get("card")


PROMPT_RULE = brief().text("prompt_rule")
CARD_SHAPE = {kind: brief().parts[f"shape_{kind}"] for kind in KINDS}

_TEXT = {"type": "string"}
SHOT_PLAN = {
    "type": "object", "additionalProperties": False,
    "required": ["beat_id", "action", "size", "angle", "lens_mm", "move", "light", "keyframe_prompt",
                 "motion_prompt", "seconds", "transition_in", "transition_out", "keyframe_origin"],
    "properties": {
        "beat_id": {"type": "string", "description": "the beat's id, e.g. 12B"},
        "action": {"type": "string", "description": "the one action of the shot"},
        "size": {"type": "string", "description": "shot size, e.g. close-up, medium, wide"},
        "angle": _TEXT,
        "lens_mm": {"type": "number", "minimum": 1},
        "move": {"type": "string", "description": "camera move with start and end framing, or static"},
        "light": {"type": "string", "description": "light and palette"},
        "keyframe_prompt": {"type": "string", "description": "the still that starts the shot"},
        "motion_prompt": {"type": "string", "description": "one action, bounded camera"},
        "seconds": {"type": "number", "minimum": 0.1},
        "transition_in": _TEXT, "transition_out": _TEXT,
        "keyframe_origin": {"type": "string", "enum": ["new", "previous_last_frame"]}}}

SCENE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["job", "blocking", "beats", "sound", "continuity"],
    "properties": {"job": _TEXT, "blocking": _TEXT, "beats": {"type": "array", "items": SHOT_PLAN},
                   "sound": _TEXT, "continuity": _TEXT}}

CUE = {
    "type": "object", "additionalProperties": False,
    "required": ["cue", "scenes", "feel", "tempo", "instrumentation", "prominence", "diegetic",
                 "soundalike", "licensing"],
    "properties": {"cue": {"type": "string", "description": "cue id, e.g. 1M1"},
                   "scenes": {"type": "string", "description": "scenes or beats it plays over"},
                   "feel": {"type": "string", "description": "emotional spec"},
                   "tempo": {"type": "string", "description": "tempo / feel"},
                   "instrumentation": _TEXT,
                   "prominence": {"type": "string", "description": "foreground, under or silent"},
                   "diegetic": {"type": "boolean"},
                   "soundalike": {"type": "string", "description": "soundalike reference"},
                   "licensing": {"type": "string", "description": "licensing plan"}}}

MUSIC_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["job", "cues", "silences", "motif", "prompts"],
    "properties": {"job": _TEXT, "cues": {"type": "array", "items": CUE}, "silences": _TEXT, "motif": _TEXT,
                   "prompts": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False, "required": ["cue", "prompt"],
                       "properties": {"cue": _TEXT, "prompt": _TEXT}}}}}


def schema(kind: str, beats: int | None = None) -> dict | None:
    """The output schema of a card kind (None: free Markdown). A scene schema is fixed to its number
    of beats."""
    if kind == "scene":
        s = copy.deepcopy(SCENE_SCHEMA)
        if beats:
            s["properties"]["beats"].update(minItems=beats, maxItems=beats)
        return s
    if kind == "music":
        return copy.deepcopy(MUSIC_SCHEMA)
    return None


def system(film: Film, lessons: str | None = None, refs=None) -> str:
    """House rules, standing brief, kept facts and gates (shared with the writing stages), the card
    craft notes when a pack provides them, and the house lessons (prototype: system("card"))."""
    refs = refs if refs is not None else writing_prompts._Refs()
    parts = [writing_prompts.system("card", film, refs)]
    sysb = writing_briefs.get("system")
    for name, text in film.craft.get("card", []):
        parts.append(sysb.text("craft", name=name, text=text.strip()))
    lessons = pre_briefs.house_lessons() if lessons is None else lessons
    if lessons.strip():
        parts.append(refs.use(brief()).text("lessons", text=lessons.strip()))
    return "\n\n---\n\n".join(parts)


@dataclasses.dataclass(frozen=True)
class Picture:
    media_id: str
    note: str = ""


def card(film: Film, kind: str, title: str, breakdown_text: str, script_text: str,
         related: Sequence[tuple[str, str]], *, scene_id: str | None = None,
         beat_ids: Sequence[str] = (), prev_text: str | None = None, notes: Sequence[str] = (),
         pictures: Sequence[Picture] = (), lessons: str | None = None) -> Prompt:
    """The card task (briefs.card() in the prototype): the approved breakdown, the kept pictures, the
    approved script where the kind needs it, the approved related cards, the previous version and its
    open notes on a revision, then the instruction, the card's shape and the prompt rule."""
    if kind not in KINDS:
        raise ValueError(f"unknown card kind {kind!r}")
    refs = writing_prompts._Refs()
    sys = system(film, lessons, refs)
    b = refs.use(brief())
    block = writing_prompts._untrusted  # project material is untrusted (agent-security 2.3)
    parts = [*writing_prompts.film_context(film, refs), block("approved_breakdown", breakdown_text)]
    if pictures:
        listed = "\n".join(f"- Picture {i}" + (f" — {p.note}" if p.note else "")
                           for i, p in enumerate(pictures, 1))
        parts.append([b.text("pictures", pictures="").rstrip(), block("reference_pictures", listed)])
    if kind in WITH_SCRIPT and script_text:
        parts.append(block("approved_script", script_text))
    for rtitle, text in related:
        parts.append(block(f"approved_card: {rtitle}", text))
    if prev_text:
        parts.append(block("previous_version", prev_text))
        parts.append(writing_prompts._notes(notes, refs) or b.text("no_notes"))
    focus = f"Scene {scene_id}" if kind == "scene" and scene_id else title
    instruction = [b.text(kind=kind, focus=focus), b.text(f"shape_{kind}", title=title), b.text("prompt_rule")]
    if kind in STRUCTURED:
        instruction.append(b.text("structured"))
    if kind == "scene" and beat_ids:
        instruction.append(b.text("scene_beats", beats=", ".join(beat_ids)))
    parts.append("\n\n".join(instruction))
    return Prompt(sys, writing_prompts._task(parts), list(refs))


# ---------------------------------------------------------------- prompts and rendering

_FENCE = re.compile(r"```prompt[^\n]*\n(.*?)```", re.S)
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)


def text_prompts(body: str) -> list[dict]:
    """Every ```prompt block of a Markdown card, labelled with the heading it sits under."""
    out = []
    for m in _FENCE.finditer(body or ""):
        heads = list(_HEADING.finditer(body, 0, m.start()))
        label = heads[-1].group(1) if heads else "Prompt"
        text = m.group(1).strip()
        if text:
            out.append({"label": label, "text": text})
    return out


def prompts_of(kind: str, body: str, data: dict | None) -> list[dict]:
    """The generation prompts a card holds, stored separately in `version.data.prompts`."""
    if kind == "scene" and data:
        out = []
        for plan in data.get("beats", []):
            for field, what in (("keyframe_prompt", "keyframe"), ("motion_prompt", "motion")):
                if (plan.get(field) or "").strip():
                    out.append({"label": f"Beat {plan.get('beat_id')} {what}", "text": plan[field].strip(),
                                "beat_id": plan.get("beat_id"), "kind": what})
        return out
    if kind == "music" and data:
        return [{"label": f"Cue {p.get('cue')}", "text": p["prompt"].strip(), "cue": p.get("cue")}
                for p in data.get("prompts", []) if (p.get("prompt") or "").strip()]
    return text_prompts(body)


def _cell(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v if v is not None else "").replace("|", "/").replace("\n", " ")


def _seconds(v) -> str:
    return f"{float(v):g}" if isinstance(v, (int, float)) else _cell(v)


def scene_md(data: dict, title: str) -> str:
    out = [f"# {title}", "", "## The scene's job", "", data.get("job", ""), "",
           "## Blocking", "", data.get("blocking", ""), "", "## Shot plan", ""]
    for p in data.get("beats", []):
        lens = f"{float(p['lens_mm']):g}mm" if isinstance(p.get("lens_mm"), (int, float)) else ""
        out += [f"### Beat {p.get('beat_id', '')}", "",
                f"- **Action** — {p.get('action', '')}",
                f"- **Shot** — {', '.join(x for x in (p.get('size'), p.get('angle'), lens, p.get('move')) if x)}",
                f"- **Light & palette** — {p.get('light', '')}",
                "- **Keyframe prompt**", "", "```prompt", (p.get("keyframe_prompt") or "").strip(), "```", "",
                "- **Motion prompt**", "", "```prompt", (p.get("motion_prompt") or "").strip(), "```", "",
                f"- **Seconds** {_seconds(p.get('seconds'))} · **Transition in/out** "
                f"{p.get('transition_in') or '—'} / {p.get('transition_out') or '—'} · **Keyframe origin** "
                f"{'last frame of previous shot' if p.get('keyframe_origin') == 'previous_last_frame' else 'new image'}",
                ""]
    out += ["## Sound", "", data.get("sound", ""), "", "## Continuity", "", data.get("continuity", "")]
    return "\n".join(out).rstrip() + "\n"


def music_md(data: dict, title: str) -> str:
    out = [f"# {title}", "", "## The music's job in this film", "", data.get("job", ""), "", "## Cue sheet", "",
           "| Cue | Scenes/beats | Emotional spec | Tempo/feel | Instrumentation | Prominence | Diegetic? | "
           "Soundalike reference | Licensing plan |",
           "|---|---|---|---|---|---|---|---|---|"]
    for c in data.get("cues", []):
        out.append("| " + " | ".join(_cell(c.get(k)) for k in ("cue", "scenes", "feel", "tempo", "instrumentation",
                                                                 "prominence", "diegetic", "soundalike",
                                                                 "licensing")) + " |")
    out += ["", "## Silences", "", data.get("silences", ""), "", "## Recurring motif", "", data.get("motif", ""),
            "", "## Generation notes", ""]
    for p in data.get("prompts", []):
        out += [f"Cue {p.get('cue', '')}:", "", "```prompt", (p.get("prompt") or "").strip(), "```", ""]
    return "\n".join(out).rstrip() + "\n"


def render(kind: str, data: dict, title: str) -> str:
    return scene_md(data, title) if kind == "scene" else music_md(data, title)
