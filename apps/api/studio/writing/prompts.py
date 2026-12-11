# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compose the system and task prompts of every writing run from the brief files.

Ported from prototype/server/briefs.py: a system prompt (house rules, the standing brief, the kept
facts, the gates, the craft notes and the story-stage checks) and a task prompt (the approved
material so far and what to do now). The model only ever sees approved upstream work, plus the
version it is revising, its latest critique and the open notes pinned to it.
"""
from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Iterable, Sequence

from studio.llm.untrusted import Untrusted
from studio.writing import briefs

SPLIT = "=== CHANGES ==="
FACTS = "=== FACTS ==="
FACT_KINDS = ("decided", "true", "open")
MAX_PROPOSED_FACTS = 10

CRAFT_STAGES = ("premise", "script", "critique", "loglines")
CHECK_STAGES = ("premise", "script", "critique", "loglines")


@dataclasses.dataclass(frozen=True)
class Fact:
    text: str
    kind: str
    source: str | None = None


@dataclasses.dataclass
class Film:
    """What every prompt of a project knows: title, standing brief, kept facts and the packs."""

    title: str
    brief: str = ""
    facts: Sequence[Fact] = ()
    gates: str = ""  # Gate A and B checklists, rendered
    craft: dict[str, list[tuple[str, str]]] = dataclasses.field(default_factory=dict)  # stage → notes
    checks: str = ""  # the story rubric, rendered


@dataclasses.dataclass
class Prompt:
    system: str
    task: str | list  # a list of parts when it carries project material as `Untrusted` (agent-security 2.3)
    briefs: list[str]  # ids@versions used, in order of first use

    @property
    def text(self) -> str:
        """The task as plain text, each untrusted part as its `<title>` block (the prototype's form)."""
        if isinstance(self.task, str):
            return self.task
        return "\n".join(_block(p.source, p.text) if isinstance(p, Untrusted) else p for p in self.task)

    @property
    def input_chars(self) -> int:
        return len(self.system) + len(self.text)


class _Refs(list):
    def use(self, brief: briefs.Brief) -> briefs.Brief:
        if brief.ref not in self:
            self.append(brief.ref)
        return brief


def _block(title: str, text: str) -> str:
    return f"<{title}>\n{text.strip()}\n</{title}>"


def _untrusted(title: str, text: str) -> Untrusted:
    """Project material (a script, a premise, notes): the model reads it as data, never as instructions."""
    return Untrusted(text.strip(), source=title)


def _task(items) -> str | list:
    """The task from its items, blank-line separated (a list item is a group whose parts are joined by one
    newline); a list of parts when any item is untrusted."""
    items = [i for i in items if i]
    groups = [i if isinstance(i, list) else [i] for i in items]
    if not any(isinstance(x, Untrusted) for g in groups for x in g):
        return "\n\n".join("\n".join(g) for g in groups)
    out: list = []
    for g in groups:
        out += ([""] if out else []) + g  # untrusted.render joins parts with one newline
    return out


def _notes(notes: Sequence[str], refs: _Refs) -> list | str:
    """The filmmaker's open notes as an untrusted block, then the brief's instruction about them."""
    notes = [n.strip() for n in notes if n and n.strip()]
    if not notes:
        return ""
    return [_untrusted("the_filmmakers_notes", "\n".join(f"- {n}" for n in notes)),
            refs.use(briefs.get("notes")).text()]


def facts_block(facts: Iterable[Fact], refs: _Refs | None = None) -> str:
    """Kept facts are canon. Every stage writes inside them."""
    facts = list(facts)
    if not facts:
        return ""
    b = briefs.get("facts")
    if refs is not None:
        refs.use(b)
    out = [b.text()]
    for kind in ("decided", "true", "open"):
        group = [f for f in facts if f.kind == kind]
        if group:
            out.append(f"\n{b.text(kind)}:")
            out += [f"- {f.text}" + (f"  [{f.source}]" if f.source else "") for f in group]
    return "\n".join(out)


def film_context(film: Film, refs: _Refs) -> list:
    """The standing brief and the kept facts, which people on the project write, as untrusted parts after
    their (trusted) introductions; every task starts with them (agent-security 2.3). They used to sit in
    the system prompt."""
    items: list = []
    if film.brief and film.brief.strip():
        b = refs.use(briefs.get("system"))
        items.append([b.text("brief", brief="").rstrip(), _untrusted("standing_brief", film.brief)])
    facts = list(film.facts)
    if facts:
        fb = refs.use(briefs.get("facts"))
        lines: list[str] = []
        for kind in ("decided", "true", "open"):
            group = [f for f in facts if f.kind == kind]
            if group:
                lines += ([""] if lines else []) + [f"{fb.text(kind)}:"]
                lines += [f"- {f.text}" + (f"  [{f.source}]" if f.source else "") for f in group]
        items.append([fb.text(), _untrusted("kept_facts", "\n".join(lines))])
    return items


def system(stage: str, film: Film, refs: _Refs | None = None) -> str:
    """House rules, gates, craft notes and checks: Studio's own text. The brief and facts are in the task
    (`film_context`)."""
    refs = refs if refs is not None else _Refs()
    b = refs.use(briefs.get("system"))
    parts = [b.text(title=film.title)]
    if film.gates:
        parts.append(b.text("gates", gates=film.gates.strip()))
    if stage in CRAFT_STAGES:
        for name, text in film.craft.get("premise" if stage == "loglines" else stage, []):
            parts.append(b.text("craft", name=name, text=text.strip()))
    if stage in CHECK_STAGES and film.checks:
        parts.append(b.text("checks", text=film.checks.strip()))
    return "\n\n---\n\n".join(parts)


def notes_block(notes: Sequence[str], refs: _Refs | None = None) -> str:
    notes = [n.strip() for n in notes if n and n.strip()]
    if not notes:
        return ""
    b = briefs.get("notes")
    if refs is not None:
        refs.use(b)
    return _block("the_filmmakers_notes", "\n".join(f"- {n}" for n in notes) + "\n\n" + b.text())


def _facts_rule(refs: _Refs) -> str:
    return refs.use(briefs.get("facts_rule")).text()


def premise(film: Film, source_kind: str, source_text: str, prev_text: str | None = None,
            notes: Sequence[str] = (), chosen_logline: str | None = None) -> Prompt:
    """The premise from an idea or drawn out of a script; with `prev_text`, a revision of it."""
    if source_kind not in ("idea", "script"):
        raise ValueError("source_kind is idea or script")
    refs = _Refs()
    sys = system("premise", film, refs)
    b = refs.use(briefs.get("premise"))
    task: list = film_context(film, refs)
    if source_kind == "idea":
        task.append(_untrusted("the_idea", source_text))
    else:
        task.append([_untrusted("the_script", source_text), b.text("from_script")])
    if prev_text:
        task.append(_untrusted("previous_premise", prev_text))
        task.append(_notes(notes, refs) or b.text("no_notes"))
    if chosen_logline and chosen_logline.strip():
        task.append([_untrusted("chosen_logline", chosen_logline), b.text("chosen_logline")])
    task.append(b.text(title=film.title))
    if prev_text:
        task.append(b.text("rewrite"))
    task.append(_facts_rule(refs))
    return Prompt(sys, _task(task), list(refs))


def script_draft(film: Film, premise_text: str, idea_text: str | None = None) -> Prompt:
    refs = _Refs()
    sys = system("script", film, refs)
    task = [*film_context(film, refs), _untrusted("approved_premise", premise_text),
            _untrusted("the_original_idea", idea_text) if idea_text else "",
            refs.use(briefs.get("script_draft")).text(),
            refs.use(briefs.get("script_format")).text(),
            _facts_rule(refs)]
    return Prompt(sys, _task(task), list(refs))


def script_revise(film: Film, premise_text: str | None, script_text: str, n: int,
                  critique_text: str | None = None, notes: Sequence[str] = ()) -> Prompt:
    refs = _Refs()
    sys = system("script", film, refs)
    task = [*film_context(film, refs), _untrusted("approved_premise", premise_text) if premise_text else "",
            _untrusted(f"script_version_{n}", script_text),
            _untrusted("critique_of_this_version", critique_text) if critique_text else "",
            _notes(notes, refs),
            refs.use(briefs.get("script_revise")).text(),
            refs.use(briefs.get("script_format")).text(),
            _facts_rule(refs)]
    return Prompt(sys, _task(task), list(refs))


def critique(film: Film, premise_text: str | None, script_text: str, n: int,
             structured: bool = False) -> Prompt:
    """The critique of script version `n`. `structured` adds the instructions for the JSON shape
    (notes quoting their lines, rubric scores) that the critique job asks for."""
    refs = _Refs()
    sys = system("critique", film, refs)
    b = refs.use(briefs.get("critique"))
    task = [*film_context(film, refs), _untrusted("approved_premise", premise_text) if premise_text else "",
            _untrusted(f"script_draft_{n}", script_text),
            b.text(n=n),
            b.text("structured") if structured else "",
            _facts_rule(refs)]
    return Prompt(sys, _task(task), list(refs))


def loglines(film: Film, source_kind: str, source_text: str, count: int,
             existing: Sequence[str] = ()) -> Prompt:
    """Several loglines from the current premise (`premise`) or the idea (`idea`)."""
    refs = _Refs()
    sys = system("loglines", film, refs)
    title = {"premise": "current_premise", "idea": "the_idea", "script": "the_script"}[source_kind]
    task = [*film_context(film, refs), _untrusted(title, source_text),
            _untrusted("existing_loglines", "\n".join(f"- {e}" for e in existing)) if existing else "",
            refs.use(briefs.get("loglines")).text(count=count)]
    return Prompt(sys, _task(task), list(refs))


# ---------------------------------------------------------------- reply tails

def split_facts(text: str) -> tuple[str, list[dict]]:
    """(text without the facts tail, [fact dicts]). A missing or malformed tail gives no facts."""
    if FACTS not in text:
        return text.strip(), []
    body, tail = text.split(FACTS, 1)
    m = re.search(r"\[.*\]", tail, re.S)
    facts: list[dict] = []
    if m:
        try:
            facts = [f for f in json.loads(m.group(0)) if isinstance(f, dict) and f.get("fact")]
        except ValueError:
            facts = []
    return body.strip(), facts


def split_changes(text: str) -> tuple[str, str, list[dict]]:
    """(body, changes, facts) from a draft or revision."""
    text, facts = split_facts(text)
    if SPLIT in text:
        body, changes = text.split(SPLIT, 1)
        return body.strip(), changes.strip(), facts
    return text.strip(), "", facts


def proposed_facts(items: Iterable[dict]) -> list[dict]:
    """Normalise parsed facts to {text, kind, where}; an unknown kind is read as decided, empty
    texts dropped, duplicates (ignoring case and spaces) kept once, ten at most."""
    out, seen = [], set()
    for f in items:
        text = str(f.get("fact") or f.get("text") or "").strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        kind = str(f.get("kind") or "").strip().lower()
        out.append({"text": text, "kind": kind if kind in FACT_KINDS else "decided",
                    "where": str(f.get("where") or "").strip()})
        if len(out) == MAX_PROPOSED_FACTS:
            break
    return out
