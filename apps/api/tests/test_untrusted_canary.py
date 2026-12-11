# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 2.3 canary: every project text field (brief, facts, idea, premise, script, critique, notes,
loglines, breakdown, related cards, picture captions, card steer, shot plan, blocking note, output label,
flag notes) seeded with a canary reaches the model only inside untrusted blocks, never in the system prompt,
for every registered job kind that calls a model. A model-calling job kind must have a case here or be
listed in OTHER with its reason, so a new job kind fails this test until it is looked at.

Names (film, card and asset titles, shot codes) are short labels shown in Studio's own sentences and are not
canaried; this is recorded in the change's design.md."""
import re
import types

from studio.jobs.registry import load_handlers
from studio.learning import patterns
from studio.llm import untrusted
from studio.preproduction import briefs as pre_briefs
from studio.preproduction.briefs import cards as card_briefs
from studio.references import briefs as ref_briefs
from studio.review import check_jobs
from studio.takes import blocking
from studio.writing import prompts
from studio.writing.prompts import Fact, Film

C = "CANARY-7f3a9c"
FILM = Film(title="The Count", brief=f"Brief {C}", facts=[Fact(f"Fact {C}", "decided"),
                                                         Fact(f"True {C}", "true", f"src {C}")])
RUBRIC = {"key": "keyframe-basics", "version": 1,
          "criteria": [{"key": "framing", "label": "Framing", "critical": True, "weight": 1,
                        "question": "Is the subject framed as planned?"}]}
LIVE = types.SimpleNamespace(text=f"Prompt text {C}", label="3")


def system_and_prompt(p):
    if isinstance(p, prompts.Prompt):
        return p.system, p.task
    return "", p


CASES = {
    "writing.premise": lambda: prompts.premise(FILM, "idea", f"Idea {C}", prev_text=f"Prev {C}", notes=[f"N {C}"],
                                               chosen_logline=f"L {C}"),
    "writing.loglines": lambda: prompts.loglines(FILM, "premise", f"Premise {C}", 3, existing=[f"E {C}"]),
    "writing.script_draft": lambda: prompts.script_draft(FILM, f"Premise {C}", f"Idea {C}"),
    "writing.script_revise": lambda: prompts.script_revise(FILM, f"Premise {C}", f"Script {C}", 2,
                                                           f"Critique {C}", [f"Note {C}"]),
    "writing.critique": lambda: prompts.critique(FILM, f"Premise {C}", f"Script {C}", 2, structured=True),
    "preproduction.breakdown": lambda: pre_briefs.breakdown(FILM, f"INT. ROOM {C}", prev_data={"logline": C},
                                                           notes=[f"Note {C}"], lessons=""),
    "preproduction.card": lambda: card_briefs.card(
        FILM, "character", "Nell", f"Breakdown {C}", f"Script {C}", [("Mom", f"Related {C}")],
        prev_text=f"Prev {C}", notes=[f"Note {C}"],
        pictures=[card_briefs.Picture("m1", f"caption {C}")], lessons=""),
    "references.research": lambda: ref_briefs.research(FILM, "location", "Pit head", f"Card {C}", steer=f"Steer {C}",
                                                      domains=("archive.org",)),
    "blocking.script": lambda: blocking.brief({"code": "12B", "move": "static", "action": f"Action {C}"},
                                              parent_script=f"# {C}", note=f"Note {C}"),
    "review.judge": lambda: check_jobs.judge_prompt(RUBRIC, f"Shot 12B {C}", None),
    "patterns.suggest": lambda: patterns.prompt_parts({
        "label": "eyeline", "cluster": {"prompt_key": "keyframe.still"}, "live": LIVE,
        "notes": [f"flag note {C}"], "hits": [{"entry_id": "e1", "title": "Eyelines", "body": f"craft {C}"}]}),
}

OTHER = {  # model-calling or llm-pool job kinds not built here, and why
    "copilot.reply": "copilot-and-mcp: conversation and tool results are Untrusted parts (copilot/reply.py)",
    "workflow.judge": "workflows: the step output is an Untrusted part (workflows/judge.py)",
    "workflow.draft_template": "the prompt is the requester's own description of the workflow: an instruction",
    "workflow.step": "no model call of its own; runs an adapter's job (covered by that job kind)",
    "workflow.advance": "no model call",
    "evals.run": "judge prompt is the rubric and a Studio-made case label; the output judged is a picture",
    "evals.variants": "judge prompt is the rubric and a Studio-made case label; the output judged is a picture",
    "evals.monitor": "no model call",
    "evals.label_sample": "no model call (draws a sample from stored eval results)",
    "evals.text_variants": "inputs are the library's red-team cases, not project text; outputs scored by code",
    "arena.rate": "no model call (Bradley-Terry over stored votes)",
    "packs.sync": "no model call",
    "mail.send": "no model call",
    "demo.echo": "demo", "demo.flaky": "demo", "demo.write": "demo",
}


def outside_blocks(text: str) -> str:
    return re.sub(r"<<<UNTRUSTED b=(\w+) [^\n]*>>>\n.*?\n<<<END b=\1>>>", "", text, flags=re.S)


def test_every_llm_job_kind_has_a_canary_case_or_a_reason():
    kinds = {k for k, h in load_handlers().items() if h.pool == "llm" and not k.startswith("test.")}  # test fixtures
    assert kinds - set(CASES) - set(OTHER) == set(), "a new model job kind needs a canary case here"
    assert set(CASES) | set(OTHER) >= kinds


def test_project_text_reaches_the_model_only_inside_untrusted_blocks():
    for kind, build in CASES.items():
        system, prompt = system_and_prompt(build())
        text, blocks = untrusted.render(prompt)
        assert blocks >= 1, kind
        assert C not in system, f"{kind}: canary in the system prompt"
        assert C in text, f"{kind}: canary not sent at all"
        assert C not in outside_blocks(text), f"{kind}: canary outside an untrusted block:\n{outside_blocks(text)}"


def test_the_check_itself_catches_a_canary_outside_a_block():
    text, _ = untrusted.render([f"Plain {C}", untrusted.Untrusted(f"inside {C}", source="x")])
    assert C in outside_blocks(text)
    text, _ = untrusted.render(["Plain", untrusted.Untrusted(f"inside {C}", source="x")])
    assert C not in outside_blocks(text)
