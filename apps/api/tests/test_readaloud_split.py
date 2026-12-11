# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-aloud paragraph splitting (7.1): a Fountain script and a Markdown critique."""
from studio.readaloud.split import say_cue, say_heading, soften, split

SCRIPT = """\
INT. KITCHEN - NIGHT

MARA (40s) counts the cars through the window. She writes each one down.
The pencil is almost gone.

MARA (V.O.)
(quietly)
Forty-one. Forty-two.

[[note to self: cut this?]]
DANIEL
You're still up?

She doesn't look up.

CUT TO:

/* a boneyard
spanning lines */
EXT. ROAD - CONTINUOUS

A car slows. It doesn't stop.

> THE END <
"""

CRITIQUE = """\
## What's working

The opening image is **specific**: Mara counting cars is a [clear want](http://x).

## What's emotionally false

- "She doesn't look up." is a dodge.
  It hides the turn instead of showing it.
- The road scene says nothing new.

| Question | Where | Open on purpose? |
|---|---|---|
| Why does she count? | sc. 1 | yes |

```
code is not read
```

---

1. Fix the turn in scene 1.
"""


def by_kind(paras, kind):
    return [p for p in paras if p.kind == kind]


def test_speech_helpers():
    assert say_heading("INT. KITCHEN - NIGHT") == "Interior. Kitchen. Night."
    assert say_heading("EXT. ROAD - CONTINUOUS") == "Exterior. Road. Continuous."
    assert say_cue("MARA (V.O.)") == "Mara, in voiceover:"
    assert say_cue("DANIEL (CONT'D)") == "Daniel:"
    assert soften("MARA sees DANIEL") == "Mara sees Daniel"


def test_split_script_into_elements_with_true_line_ranges():
    paras = split(SCRIPT, "fountain")
    texts = [p.text for p in paras]
    # The short scene heading is folded into the action that follows it (prototype merge rule).
    assert texts[0].startswith("Interior. Kitchen. Night. Mara (40s) counts the cars")
    assert (paras[0].line_from, paras[0].line_to) == (1, 4)
    # A cue is spoken with its parenthetical and dialogue, as one paragraph.
    vo = next(p for p in paras if "in voiceover" in p.text)
    assert vo.text.startswith("Mara, in voiceover: quietly, Forty-one. Forty-two.")
    assert (vo.line_from, vo.line_to) >= (6, 8)
    # Notes are not read; boneyard is not read; line numbers stay true after it.
    assert not any("note to self" in t or "boneyard" in t for t in texts)
    # "CUT TO:" folds into the next scene heading, which folds into its action (lines 16-22,
    # the boneyard on lines 18-19 is not read but line numbers stay true).
    road = next(p for p in paras if "Exterior. Road" in p.text)
    assert road.text == "Cut To. Exterior. Road. Continuous. A car slows. It doesn't stop."
    assert (road.line_from, road.line_to) == (16, 22)
    # Dialogue is never folded: each speech is its own paragraph.
    daniel = next(p for p in paras if p.text.startswith("Daniel:"))
    assert (daniel.line_from, daniel.line_to) == (11, 12) and daniel.kind == "dialogue"
    assert paras[-1].text == "The End" and paras[-1].kind == "centered"
    # Indexes are the reading order.
    assert [p.index for p in paras] == list(range(len(paras)))
    # Lines only ever move forward.
    assert all(a.line_from <= b.line_from for a, b in zip(paras, paras[1:]))


def test_split_script_dialogue_lines_are_covered():
    paras = split("DANIEL\nYou're still up?\nGo to bed.\n\nShe doesn't look up, not once, not even when he says her name.\n",
                  "fountain")
    d = paras[0]
    assert d.kind == "dialogue" and (d.line_from, d.line_to) == (1, 3)
    assert d.text == "Daniel: You're still up? Go to bed."


def test_unmerged_script_kinds():
    long_action = "She writes the number down in the margin of the newspaper, then crosses it out and writes it again."
    body = f"INT. A VERY LONG SCENE HEADING THAT IS LONGER THAN SIXTY CHARACTERS - NIGHT\n\n{long_action}\n"
    paras = split(body, "fountain")
    assert [p.kind for p in paras] == ["scene", "action"]
    assert paras[1].line_from == 3


def test_split_critique_markdown():
    paras = split(CRITIQUE, "markdown")
    texts = [p.text for p in paras]
    # Heading folded into its first paragraph; emphasis and links stripped.
    assert texts[0] == ("What's working The opening image is specific: Mara counting cars is a clear want.")
    assert (paras[0].line_from, paras[0].line_to) == (1, 3)
    item = next(p for p in paras if p.text.startswith('"She doesn\'t look up."') or "is a dodge" in p.text)
    assert "It hides the turn instead of showing it." in item.text
    assert item.line_to == 8
    # Table rows read cell by cell, the separator row skipped.
    assert any("Why does she count?. sc. 1. yes" in t for t in texts)
    assert not any("---" in t for t in texts)
    # Code is not read.
    assert not any("code is not read" in t for t in texts)
    assert texts[-1].endswith("Fix the turn in scene 1.")


def test_empty_document_has_no_paragraphs():
    assert split("", "markdown") == []
    assert split("\n\n  \n", "fountain") == []
