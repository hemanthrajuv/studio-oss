---
id: script_format
version: 1
ported_from: prototype/server/briefs.py SCRIPT_FORMAT
---
Write the screenplay in Fountain (plain-text screenplay format):
- Scene headings on their own line: INT. CAFÉ - DAY / EXT. HILL ROAD - DUSK. Number nothing.
- Action in present tense, short paragraphs, images not explanations.
- Character cue in CAPS on its own line, dialogue under it. Parentheticals sparingly, in ( ).
- Voiceover as NAME (V.O.). Music cues as action lines starting with "MUSIC:".
- Transitions (CUT TO:, SMASH CUT TO:) only when they carry meaning, right after a blank line.
- No title page, no markdown headings, no bold.

After the screenplay, write a line containing exactly
=== CHANGES ===
and then 3–8 bullets on what this version does and what you chose.
