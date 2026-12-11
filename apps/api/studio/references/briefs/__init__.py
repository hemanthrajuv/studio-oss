# SPDX-License-Identifier: AGPL-3.0-or-later
"""The research brief and schema, ported from prototype/server/briefs.py (`RESEARCH_SCHEMA`,
`research()`)."""
from __future__ import annotations

import copy
import pathlib

from studio.llm.untrusted import Untrusted
from studio.writing import briefs as writing_briefs
from studio.writing import prompts as writing_prompts
from studio.writing.prompts import Film, Prompt

DIR = pathlib.Path(__file__).parent
KINDS = ("character", "location", "prop")

RESEARCH_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["pictures", "facts"],
    "properties": {
        "pictures": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["image_url", "page_url", "title", "take"],
            "properties": {
                "image_url": {"type": "string", "description": "direct link to the image file"},
                "page_url": {"type": "string", "description": "the page it was found on"},
                "title": {"type": "string"},
                "take": {"type": "string", "description": "what to take from this picture, in one line"}}}},
        "facts": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["fact", "source_url"],
            "properties": {"fact": {"type": "string"}, "source_url": {"type": "string"}}}}}}


def get() -> writing_briefs.Brief:
    path = DIR / "research.md"
    return writing_briefs.parse(path.read_text(), path.name)


def schema() -> dict:
    return copy.deepcopy(RESEARCH_SCHEMA)


def untrusted_block(name: str, text: str) -> Untrusted:
    """Material written by people or fetched from outside, as an `Untrusted` part: the gateway renders it
    inside a block with a per-call boundary and tells the model to treat it as data (agent-security 2.3)."""
    return Untrusted(text or "", source=name)


def research(film: Film, kind: str, title: str, card_text: str, steer: str = "",
             domains: tuple[str, ...] = ()) -> Prompt:
    """The research task: the approved card and the steer (as untrusted material), then the ported
    instruction and the allowed sites."""
    if kind not in KINDS:
        raise ValueError("only characters, locations and props are researched")
    refs = writing_prompts._Refs()
    sys = writing_prompts.system("research", film, refs)
    b = refs.use(get())
    task = [*writing_prompts.film_context(film, refs), b.text("untrusted"),
            untrusted_block("approved_card", card_text)]
    if steer.strip():
        task.append(untrusted_block("steer", steer.strip()))
    task.append(b.text(title=title, what=b.text(f"what_{kind}"), kind=kind))
    if domains:
        task.append(b.text("domains", domains=", ".join(domains)))
    return Prompt(sys, writing_prompts._task(task), list(refs))
