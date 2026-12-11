# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quote anchoring for critique notes (5.2): exact, then longest-sentence fallback, line mapping."""
from studio.writing.anchor import locate

SCRIPT = """\
INT. KITCHEN - NIGHT

MARA (40s) counts the cars through the window. She writes each one
down. The pencil is almost gone.

DANIEL
You're still up? It's nearly two — come to bed.

She doesn't look up.
"""


def test_exact_quote_maps_to_its_line():
    a = locate(SCRIPT, "She doesn't look up.")
    assert a.located and (a.line_from, a.line_to) == (9, 9) and a.matched == "exact"
    assert SCRIPT[a.start:a.end] == "She doesn't look up."


def test_curly_quotes_and_dashes_match_straight_ones():
    a = locate(SCRIPT, "“She doesn’t look up.”")
    assert a.located and a.line_from == 9
    b = locate(SCRIPT, "It's nearly two - come to bed.")
    assert b.located and b.line_from == 7


def test_quote_across_a_wrapped_line():
    a = locate(SCRIPT, "She writes each one down. The pencil is almost gone.")
    assert a.located and (a.line_from, a.line_to) == (3, 4)


def test_ellipses_and_surrounding_marks_are_ignored():
    a = locate(SCRIPT, "…counts the cars through the window…")
    assert a.located and a.line_from == 3


def test_paraphrase_with_one_true_sentence_falls_back_to_it():
    # The critic paraphrased the first part; the longest real sentence still anchors the note.
    a = locate(SCRIPT, "Mara is counting. You're still up? It's nearly two — come to bed.")
    assert a.located and a.matched == "sentence" and a.line_from == 7


def test_pure_paraphrase_is_not_located():
    a = locate(SCRIPT, "Mara ignores Daniel when he asks her to come to bed.")
    assert not a.located and a.line_from is None


def test_empty_quote_is_not_located():
    assert not locate(SCRIPT, "").located
    assert not locate(SCRIPT, None).located
