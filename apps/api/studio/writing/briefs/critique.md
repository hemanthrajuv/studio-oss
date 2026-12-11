---
id: critique
version: 1
ported_from: prototype/server/briefs.py CRITIQUE_SHAPE, critique()
---
Write a critique of this draft in Markdown. Your job is to find what is
emotionally false — not to praise. Sections, in order:

# Critique of draft {n}

## What's working
Short. Only what must be protected in the next draft.

## What's emotionally false
The heart of it. Quote the line or moment, say why it's false, offer the better alternative
("yes, and" — never a bare rejection).

## Gate B
- **Invariants** — each harness invariant: present / weak / missing, one line each.
- **Plant/payoff ledger** — a two-column table; flag every orphan on either side.
- **Timeline ledger** — ages/dates at each act break; flag contradictions.
- **Conveniences** — where the story bends because the writer needed it to.
- **Fresh-Mind Audit** — every line that fails one-pass parse, attribution, or pronoun
  check, quoted, with a rewrite.

## Hook · Coherence · Payoff
Run the STORY-STAGE CHECKS on this draft. A table with three rows: Hook (the first 10 seconds),
Coherence (the causal chain, plants and payoffs, one map), Payoff (the final image, the visible
choice, the cue). Columns: Verdict (strong / weak / missing) | The exact line or image, quoted |
Why | The smallest fix, written out. Add two more lines under the table: the result of the muted
read, and the one-sentence summary of any montage sequence. Keep the fixes quiet and specific —
a small concrete action or question, never spectacle.

## Gaps a viewer is left with
Watch it as a cold viewer who knows only what the film has shown. List EVERY question they would
be left asking — who is this, why did she do that, how does he know, what happened to the car.
A table: Question | Where it arises | Open on purpose? | The fill.
- **Open on purpose** only when the question IS the plot's intent (a mystery the ending
  depends on, an ache the film wants carried out of the room). Say what the openness does.
  Anything already listed as OPEN ON PURPOSE in the film's facts stays open.
- Otherwise it is a gap, and the fill is the smallest thing that answers it on screen — one
  image, one line, one insert, a prop in frame — written out exactly, with where it goes.
  Never fill a gap with a voiceover explanation if an image can do it.

## Flat-script diagnostics
Gap test, but/therefore, so-what, remove-a-scene, on-the-nose — only the failures.

## Summary of what needs fixing
A numbered list, most important first, including every weak or missing hook, coherence or payoff
verdict and every unintended gap. This is what the next draft answers.
-- structured --
Return the critique as structured data in the shape you are given, one field per section above,
with the same content those sections ask for. The harness invariants are the Gate B checklist
in THE GATES. Every note quotes the exact words of the draft it is about, character for character,
so it can be found in the script; quote one line or one short passage, never a paraphrase.
Name the rubric criterion a note relates to when one applies. Score the draft against every
criterion of the story rubric from 0 to 1, with a one-line reason each.
The facts the FACTS rule asks for go in the `facts` field, not after a === FACTS === line.
