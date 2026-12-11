# SPDX-License-Identifier: AGPL-3.0-or-later
"""Golden tests: the ported briefs render the prototype's texts word for word (prototype/server/briefs.py
is loaded and compared directly), and the reply-tail parsers keep the prototype's tolerance."""
import dataclasses
import importlib.util
import pathlib

import pytest

from studio.writing import briefs, prompts
from studio.writing.prompts import Fact, Film

REPO = pathlib.Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def proto():
    spec = importlib.util.spec_from_file_location("proto_briefs", REPO / "prototype/server/briefs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FILM = Film(title="The Count", brief="Set in Bengaluru, English dialogue, no voiceover",
            facts=[Fact("Mira is 34 in act one", "decided"),
                   Fact("Night buses stop at 11:40", "true", "BMTC timetable"),
                   Fact("Why did he leave?", "open")],
            gates="Gate A\n- One-Sentence Ache written",
            craft={"premise": [("story-craft: premise", "Know the ache.")],
                   "script": [("story-craft: script", "Turns, not polish.")],
                   "critique": [("story-craft: critique", "Find what is false.")]},
            checks="hook: Does the first ten seconds make a promise?")


# the prototype put the brief and facts in the system prompt; Studio sends them as untrusted parts at the
# start of the task (agent-security 2.3), so task parity is checked on a film without them
BARE = dataclasses.replace(FILM, brief="", facts=())


def proto_film():
    refs = [{"kind": "fact", "status": "kept", "fact_kind": f.kind, "text": f.text, "source": f.source}
            for f in FILM.facts]
    refs.append({"kind": "fact", "status": "skipped", "fact_kind": "decided", "text": "Skipped one"})
    return {"title": FILM.title, "brief": FILM.brief, "refs": refs}


def test_every_brief_has_id_and_version():
    found = {b.id: b for b in briefs.all_briefs()}
    assert set(found) == {"system", "facts", "facts_rule", "notes", "premise", "script_format",
                          "script_draft", "script_revise", "critique", "loglines"}
    for b in found.values():
        assert b.version >= 1 and b.ref == f"{b.id}@{b.version}"


def test_system_prompt_ports_the_house_rules(proto):
    sys = prompts.system("premise", FILM)
    old = proto.system("none", {"title": FILM.title}).split("\n\n---\n\n")[0]
    # one deliberate change: the studio may be a small team
    assert old.replace("one filmmaker making", "one filmmaker or a small team making") in sys
    assert FILM.brief not in sys and "Mira is 34" not in sys
    assert "CRAFT NOTES — story-craft: premise:\n\nKnow the ache." in sys
    assert "STORY-STAGE CHECKS — hook, coherence, payoff." in sys
    assert "Gate A\n- One-Sentence Ache written" in sys


def test_facts_block_matches_prototype(proto):
    assert prompts.facts_block(FILM.facts) == proto.facts_block(proto_film())
    assert prompts.facts_block([]) == ""


def notes_after_block(text: str) -> str:
    """The prototype puts the notes brief inside the notes block; Studio puts it after the (untrusted) block."""
    brief = prompts.briefs.get("notes").text()
    return text.replace(f"\n\n{brief}\n</the_filmmakers_notes>", f"\n</the_filmmakers_notes>\n{brief}")


def test_project_material_is_untrusted_in_every_writing_prompt():
    from studio.llm.untrusted import Untrusted
    cases = {
        "premise": prompts.premise(BARE, "script", "S", prev_text="P", notes=["n"], chosen_logline="L"),
        "draft": prompts.script_draft(BARE, "P", "I"),
        "revise": prompts.script_revise(BARE, "P", "S", 2, "C", ["n"]),
        "critique": prompts.critique(BARE, "P", "S", 2),
        "loglines": prompts.loglines(BARE, "premise", "P", 3, existing=["E"]),
    }
    sources = {k: [x.source for x in v.task if isinstance(x, Untrusted)] for k, v in cases.items()}
    assert sources == {
        "premise": ["the_script", "previous_premise", "the_filmmakers_notes", "chosen_logline"],
        "draft": ["approved_premise", "the_original_idea"],
        "revise": ["approved_premise", "script_version_2", "critique_of_this_version", "the_filmmakers_notes"],
        "critique": ["approved_premise", "script_draft_2"],
        "loglines": ["current_premise", "existing_loglines"]}
    for p in cases.values():
        assert all(isinstance(x, str) and "<" not in x[:1] or isinstance(x, Untrusted) for x in p.task)


def test_premise_from_idea_contains_ported_sections(proto):
    p = prompts.premise(BARE, "idea", "A night guard counts the cars that never come back")
    assert p.text.startswith(proto.premise({"title": FILM.title}, "idea",
                                           "A night guard counts the cars that never come back"))
    assert proto.PREMISE_SHAPE.format(title=FILM.title) in p.text
    assert proto.FACTS_RULE in p.text
    assert p.briefs[0] == "system@1" and "premise@1" in p.briefs and "facts_rule@1" in p.briefs


def test_premise_from_script_and_revision(proto):
    script = "INT. GARAGE - NIGHT\n\nA counter clicks."
    p = prompts.premise(BARE, "script", script)
    assert p.text.startswith(proto.premise({"title": FILM.title}, "script", script))

    notes = ["the ache is about grief, not guilt"]
    prev = {"notes": [{"text": notes[0], "done": False}, {"text": "old", "done": True}]}
    r = prompts.premise(BARE, "idea", "An idea", prev_text="# Premise v2", notes=notes)
    expected = proto.premise({"title": FILM.title}, "idea", "An idea", prev=prev, prev_text="# Premise v2")
    assert r.text.startswith(notes_after_block(expected))
    assert "notes@1" in r.briefs
    no_notes = prompts.premise(BARE, "idea", "An idea", prev_text="# Premise v2")
    assert no_notes.text.startswith(proto.premise({"title": FILM.title}, "idea", "An idea",
                                                  prev={}, prev_text="# Premise v2"))


def test_premise_uses_chosen_logline():
    p = prompts.premise(FILM, "idea", "An idea", chosen_logline="A guard must count or lose her job")
    assert "<chosen_logline>\nA guard must count or lose her job\n</chosen_logline>" in p.text


def test_script_draft_and_revise_match_prototype(proto):
    d = prompts.script_draft(BARE, "# Premise", "the idea")
    assert d.text == proto.script_draft({"title": FILM.title}, "# Premise", "the idea")
    assert proto.SCRIPT_FORMAT in d.text

    version = {"n": 3, "notes": [{"text": "cut the speech", "done": False}]}
    r = prompts.script_revise(BARE, "# Premise", "FADE IN:", 3, "# Critique", ["cut the speech"])
    assert r.text == notes_after_block(proto.script_revise({"title": FILM.title}, "# Premise", "FADE IN:", version,
                                                            "# Critique"))
    assert "script_revise@1" in r.briefs and "notes@1" in r.briefs


def test_critique_matches_prototype(proto):
    c = prompts.critique(BARE, "# Premise", "FADE IN:", 3)
    assert c.text == proto.critique({"title": FILM.title}, "# Premise", "FADE IN:", {"n": 3})
    assert proto.CRITIQUE_SHAPE.format(n=3) in prompts.critique(FILM, None, "x", 3, structured=True).text
    assert [x.source for x in c.task if not isinstance(x, str)] == ["approved_premise", "script_draft_3"]


def test_brief_and_facts_open_every_task_as_untrusted_parts():
    from studio.llm.untrusted import Untrusted
    for p in (prompts.premise(FILM, "idea", "I"), prompts.script_draft(FILM, "P"),
              prompts.script_revise(FILM, "P", "S", 2), prompts.critique(FILM, "P", "S", 2),
              prompts.loglines(FILM, "idea", "I", 3)):
        assert p.task[0] == "The filmmaker's standing brief for this film:"
        assert p.task[1] == Untrusted(FILM.brief, source="standing_brief")
        facts = next(x for x in p.task if isinstance(x, Untrusted) and x.source == "kept_facts")
        assert "DECIDED (our choice — never contradict it):\n- Mira is 34 in act one" in facts.text
        assert "- Night buses stop at 11:40  [BMTC timetable]" in facts.text
        assert p.task[p.task.index(facts) - 1] == "THE FILM'S FACTS — kept by the filmmaker. Treat them as canon."
        assert FILM.brief not in prompts.system("premise", FILM)


def test_system_for_each_stage():
    assert "Turns, not polish." in prompts.system("script", FILM)
    assert "Turns, not polish." not in prompts.system("premise", FILM)


def test_loglines_prompt():
    p = prompts.loglines(FILM, "idea", "An idea", 5, existing=["One we have"])
    assert "Write 5 loglines" in p.text and "- One we have" in p.text and p.briefs[-1] == "loglines@1"


# ---------------------------------------------------------------- parsers

def test_split_changes_full_reply():
    reply = ("INT. ROOM - DAY\n\nShe waits.\n\n=== CHANGES ===\n- tighter\n\n=== FACTS ===\n"
             '[{"fact": "Mira is 34", "kind": "decided", "where": "1"}]')
    body, changes, facts = prompts.split_changes(reply)
    assert body == "INT. ROOM - DAY\n\nShe waits."
    assert changes == "- tighter"
    assert facts == [{"fact": "Mira is 34", "kind": "decided", "where": "1"}]


@pytest.mark.parametrize("reply", [
    "INT. ROOM - DAY\n\nShe waits.",                                   # no tails
    "INT. ROOM - DAY\n\nShe waits.\n=== FACTS ===\nnot json at all",    # malformed facts
    "INT. ROOM - DAY\n\nShe waits.\n=== FACTS ===\n[{\"fact\": ",        # cut off mid-array
    "INT. ROOM - DAY\n\nShe waits.\n=== FACTS ===\n[1, \"x\", {\"kind\": \"open\"}]",  # no fact keys
])
def test_missing_and_malformed_tails(reply):
    body, changes, facts = prompts.split_changes(reply)
    assert body == "INT. ROOM - DAY\n\nShe waits."
    assert changes == "" and facts == []


def test_proposed_facts_normalised():
    items = [{"fact": " The bus stops at 11:40 ", "kind": "TRUE", "where": "2"},
             {"fact": "the bus stops at 11:40", "kind": "decided"},
             {"fact": "Odd kind", "kind": "rumour"}] + [{"fact": f"f{i}"} for i in range(20)]
    out = prompts.proposed_facts(items)
    assert out[0] == {"text": "The bus stops at 11:40", "kind": "true", "where": "2"}
    assert out[1]["kind"] == "decided" and len(out) == 10


def test_brief_parse_errors():
    with pytest.raises(ValueError):
        briefs.parse("no front matter")
    b = briefs.parse("---\nid: x\nversion: 2\n---\nmain {a}\n-- extra --\nmore")
    assert b.text(a=1) == "main 1" and b.text("extra") == "more"
