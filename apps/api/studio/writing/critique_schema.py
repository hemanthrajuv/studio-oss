# SPDX-License-Identifier: AGPL-3.0-or-later
"""The critique as structured data: its JSON schema, rubric scoring, and its Markdown rendering.

The schema's sections are the prototype's CRITIQUE_SHAPE (prototype/server/briefs.py), in order; their
instructions live in briefs/critique.md and again as field descriptions here. Added: `notes[]`, each
quoting the exact words of the draft it is about (so it can be anchored to its lines) and naming the
rubric criterion it relates to, and `rubric_scores`, an object with one required entry per criterion
of the installed rubric, so the model cannot skip one.

`render_markdown(data, n, rubric)` writes the prototype's section headings and tables, so the reading
view (and read-aloud) match the prototype's free-Markdown critique.
"""
from __future__ import annotations

from typing import Any

from studio.writing.packs import Rubric

NOTE_KINDS = ("false", "fix", "gap", "audit")
VERDICTS = ("strong", "weak", "missing")
PRESENCE = ("present", "weak", "missing")
CHECKS = ("hook", "coherence", "payoff")


def _s(desc: str, **kw) -> dict:
    return {"type": "string", "description": desc, **kw}


def _obj(props: dict, desc: str = "") -> dict:
    out = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    if desc:
        out["description"] = desc
    return out


def _arr(items: dict, desc: str, **kw) -> dict:
    return {"type": "array", "items": items, "description": desc, **kw}


def schema(rubric: Rubric) -> dict:
    ids = [c.id for c in rubric.criteria]
    criterion = {"type": ["string", "null"], "enum": [*ids, None],
                 "description": "The rubric criterion this relates to, or null."}
    quote = _s("The exact words of the draft, character for character: one line or one short passage, "
               "never a paraphrase.")
    out = _obj({
        "working": _arr(_s("One thing to protect."),
                        "What's working. Short. Only what must be protected in the next draft."),
        "false": _arr(_obj({
            "quote": quote,
            "why": _s("Why it's emotionally false."),
            "better": _s("The better alternative (\"yes, and\" — never a bare rejection)."),
            "criterion": criterion}),
            "What's emotionally false. The heart of it."),
        "gate_b": _obj({
            "invariants": _arr(_obj({
                "check": _s("A harness invariant: one item of the Gate B checklist in THE GATES."),
                "status": {"type": "string", "enum": list(PRESENCE)},
                "note": _s("One line.")}), "Each harness invariant: present / weak / missing."),
            "plants_payoffs": _arr(_obj({
                "plant": _s("The plant, or empty when the payoff is an orphan."),
                "payoff": _s("The payoff, or empty when the plant is an orphan."),
                "orphan": {"type": "boolean", "description": "True when either side is missing."}}),
                "Plant/payoff ledger; flag every orphan on either side."),
            "timeline": _arr(_obj({
                "at": _s("The act break or scene."),
                "ages_dates": _s("Ages and dates at that point."),
                "contradiction": _s("A contradiction, or empty.")}),
                "Timeline ledger: ages/dates at each act break; flag contradictions."),
            "conveniences": _arr(_obj({"quote": quote, "note": _s("How the story bends here.")}),
                                 "Where the story bends because the writer needed it to."),
            "fresh_mind": _arr(_obj({
                "quote": quote,
                "problem": _s("Which check it fails: one-pass parse, attribution or pronoun."),
                "rewrite": _s("The rewrite, written out.")}),
                "Fresh-Mind Audit: every line that fails one-pass parse, attribution, or pronoun check."),
        }, "Gate B ledgers."),
        "hook_coherence_payoff": _arr(_obj({
            "check": {"type": "string", "enum": list(CHECKS)},
            "verdict": {"type": "string", "enum": list(VERDICTS)},
            "quote": quote,
            "why": _s("Why."),
            "fix": _s("The smallest fix, written out: a small concrete action or question, never spectacle.")}),
            "The story-stage checks: exactly three rows, Hook (the first 10 seconds), Coherence (the causal "
            "chain, plants and payoffs, one map), Payoff (the final image, the visible choice, the cue).",
            minItems=3, maxItems=3),
        "muted_read": _s("The result of the muted read."),
        "montage": _s("The one-sentence summary of any montage sequence, or empty."),
        "gaps": _arr(_obj({
            "question": _s("A question a cold viewer would be left asking."),
            "where": _s("Where it arises."),
            "quote": _s("The exact words of the draft where it arises, or empty."),
            "open_on_purpose": {"type": "boolean",
                                "description": "Only when the question IS the plot's intent. Anything "
                                               "listed as OPEN ON PURPOSE in the facts stays open."},
            "what_openness_does": _s("When open on purpose: what the openness does; else empty."),
            "fill": _s("For a gap: the smallest on-screen fill, written out exactly, with where it goes; "
                       "never a voiceover if an image can do it. Empty when open on purpose.")}),
            "Gaps a viewer is left with: EVERY question a cold viewer would be left asking."),
        "diagnostics": _arr(_obj({
            "test": _s("gap test, but/therefore, so-what, remove-a-scene, or on-the-nose"),
            "failure": _s("What failed.")}), "Flat-script diagnostics: only the failures."),
        "summary": _arr(_s("One fix."), "Summary of what needs fixing, most important first, including every "
                        "weak or missing hook, coherence or payoff verdict and every unintended gap.",
                        minItems=1),
        "notes": _arr(_obj({
            "kind": {"type": "string", "enum": list(NOTE_KINDS),
                     "description": "false: emotionally false; fix: a needed fix; gap: a viewer's gap; "
                                    "audit: a fresh-mind audit failure."},
            "quote": quote,
            "issue": _s("What is wrong, in one or two sentences."),
            "fix": _s("The fix, written out."),
            "criterion": criterion}),
            "Every point above that is about a specific line, as a note quoting that line."),
        "facts": _arr(_obj({
            "fact": _s("A fact this draft establishes or depends on that a later draft must remember."),
            "kind": {"type": "string", "enum": ["decided", "true", "open"]},
            "where": _s("Scene or beat.")}),
            "The facts the FACTS rule asks for (instead of a === FACTS === tail). Skip facts already in "
            "THE FILM'S FACTS. Ten at most.", maxItems=10),
        "rubric_scores": _obj({c.id: _obj({
            "score": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": _s("One line.")}, f"{c.name}: {c.question}") for c in rubric.criteria},
            f"Scores against every criterion of the story rubric {rubric.ref}, 0 to 1."),
    })
    out["required"].remove("facts")  # optional: replies written before it was added stay valid
    return out


def score(data: dict, rubric: Rubric) -> tuple[list[dict], float, bool]:
    """(rubric_scores as rows, weighted total, passed). A criterion the reply lacks scores 0."""
    given = data.get("rubric_scores") or {}
    rows, total_w, total = [], 0.0, 0.0
    for c in rubric.criteria:
        s = given.get(c.id) or {}
        value = min(1.0, max(0.0, float(s.get("score") or 0)))
        rows.append({"criterion_id": c.id, "name": c.name, "score": value,
                     "reason": str(s.get("reason") or ""), "weight": c.weight})
        total_w += c.weight
        total += c.weight * value
    t = round(total / total_w, 4) if total_w else 0.0
    return rows, t, t >= rubric.pass_mark


# ------------------------------------------------------------------- Markdown

def _cell(v: Any) -> str:
    return str(v or "").replace("|", "\\|").replace("\n", " ").strip()


def _q(v: str) -> str:
    v = (v or "").strip()
    return f"\u201c{v}\u201d" if v else ""


def render_markdown(data: dict, n: int, rubric: Rubric, rubric_rows: list[dict] | None = None,
                    total: float | None = None, passed: bool | None = None) -> str:
    out: list[str] = [f"# Critique of draft {n}", "", "## What's working", ""]
    out += [f"- {w}" for w in data.get("working") or []] or ["- (nothing yet to protect)"]

    out += ["", "## What's emotionally false", ""]
    for f in data.get("false") or []:
        out.append(f"- {_q(f.get('quote', ''))} — {f.get('why', '').strip()} "
                   f"**Better:** {f.get('better', '').strip()}")
    if not data.get("false"):
        out.append("- Nothing false found.")

    g = data.get("gate_b") or {}
    out += ["", "## Gate B", "", "- **Invariants**"]
    out += [f"  - {i.get('check', '')}: {i.get('status', '')} — {i.get('note', '')}" for i in g.get("invariants") or []]
    out += ["- **Plant/payoff ledger**", "", "| Plant | Payoff |", "|---|---|"]
    for p in g.get("plants_payoffs") or []:
        flag = " (orphan)" if p.get("orphan") else ""
        out.append(f"| {_cell(p.get('plant')) or '—'}{flag if not p.get('payoff') else ''} | "
                   f"{_cell(p.get('payoff')) or '—'}{flag if not p.get('plant') else ''} |")
    out += ["", "- **Timeline ledger**"]
    for t in g.get("timeline") or []:
        c = f" **Contradiction:** {t['contradiction']}" if (t.get("contradiction") or "").strip() else ""
        out.append(f"  - {t.get('at', '')}: {t.get('ages_dates', '')}.{c}")
    out.append("- **Conveniences**")
    out += [f"  - {_q(c.get('quote', ''))} — {c.get('note', '')}" for c in g.get("conveniences") or []]
    out.append("- **Fresh-Mind Audit**")
    out += [f"  - {_q(a.get('quote', ''))} — {a.get('problem', '').rstrip('. ')}. **Rewrite:** {a.get('rewrite', '')}"
            for a in g.get("fresh_mind") or []]

    out += ["", "## Hook · Coherence · Payoff", "",
            "| Check | Verdict | The exact line or image | Why | The smallest fix |", "|---|---|---|---|---|"]
    for r in data.get("hook_coherence_payoff") or []:
        out.append(f"| {_cell(r.get('check')).capitalize()} | {_cell(r.get('verdict'))} | {_cell(_q(r.get('quote', '')))} "
                   f"| {_cell(r.get('why'))} | {_cell(r.get('fix'))} |")
    out += ["", f"**Muted read:** {data.get('muted_read', '').strip()}"]
    if (data.get("montage") or "").strip():
        out.append(f"**Montage:** {data['montage'].strip()}")

    out += ["", "## Gaps a viewer is left with", "",
            "| Question | Where it arises | Open on purpose? | The fill |", "|---|---|---|---|"]
    for gap in data.get("gaps") or []:
        open_ = gap.get("open_on_purpose")
        out.append(f"| {_cell(gap.get('question'))} | {_cell(gap.get('where'))} | "
                   f"{'Yes — ' + _cell(gap.get('what_openness_does')) if open_ else 'No'} | "
                   f"{'' if open_ else _cell(gap.get('fill'))} |")

    out += ["", "## Flat-script diagnostics", ""]
    out += [f"- **{d.get('test', '')}** — {d.get('failure', '')}" for d in data.get("diagnostics") or []] \
        or ["- No failures."]

    out += ["", "## Summary of what needs fixing", ""]
    out += [f"{i}. {s}" for i, s in enumerate(data.get("summary") or [], 1)]

    if rubric_rows is not None:
        verdict = "passes" if passed else "does not pass"
        out += ["", f"## Story rubric ({rubric.ref})", "",
                f"Total **{total:.2f}** against a pass mark of {rubric.pass_mark:.2f}: the draft {verdict}.", "",
                "| Criterion | Score | Why |", "|---|---|---|"]
        out += [f"| {_cell(r['name'])} | {r['score']:.2f} | {_cell(r['reason'])} |" for r in rubric_rows]
    return "\n".join(out).rstrip() + "\n"


# Every heading the prototype's critique has, in order (checked by tests).
PROTOTYPE_HEADINGS = ("# Critique of draft", "## What's working", "## What's emotionally false", "## Gate B",
                      "**Invariants**", "**Plant/payoff ledger**", "**Timeline ledger**", "**Conveniences**",
                      "**Fresh-Mind Audit**", "## Hook · Coherence · Payoff", "## Gaps a viewer is left with",
                      "## Flat-script diagnostics", "## Summary of what needs fixing")
