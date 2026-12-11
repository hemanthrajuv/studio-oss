---
id: facts_rule
version: 1
ported_from: prototype/server/briefs.py FACTS_RULE
---
After everything else, write a line containing exactly
=== FACTS ===
and then a JSON array of the facts this work establishes or depends on that a later draft must
remember — names, ages, places, dates, how a thing works, what a character knows when, and every
question deliberately left open. Each item: {{"fact": "...", "kind": "decided" | "true" | "open",
"where": "scene or beat"}}. "true" only for real-world facts. Skip facts already in THE FILM'S
FACTS. Ten at most; only what would cause a contradiction if forgotten.
