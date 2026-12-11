# SPDX-License-Identifier: AGPL-3.0-or-later
"""Story facts (migration 0004 part 4, studio/writing/facts.py) and the facts block in prompts (6.1, 6.2)."""
import importlib.util
import uuid
from pathlib import Path

import pytest

from studio.db import tenant_session
from studio.writing import facts, prompts
from studio.writing.prompts import Fact

PROTOTYPE = Path(__file__).resolve().parents[3] / "prototype" / "server" / "briefs.py"


@pytest.fixture
def proj(person):
    p = person.project("Facts film")
    return uuid.UUID(person.company_id), uuid.UUID(p["id"]), uuid.UUID(person.me["user"]["id"])


def test_same_text_ignoring_case_and_spaces_is_one_fact(proj):
    company, project, user = proj
    with tenant_session(company) as db:
        a, new_a = facts.add(db, company, project, "Mira is 34.", "true", by=user)
        b, new_b = facts.add(db, company, project, "  mira IS 34.  ", "decided", by=user)
        assert new_a and not new_b and a.id == b.id and b.kind == "true"


def test_propose_keeps_existing_and_returns_new(proj):
    company, project, user = proj
    with tenant_session(company) as db:
        facts.add(db, company, project, "The lighthouse is dark.", status="kept", by=user)
        made = facts.propose(db, company, project, prompts.proposed_facts([
            {"fact": "The lighthouse is dark.", "kind": "true"},
            {"fact": "Who rang the bell stays open.", "kind": "open", "where": "scene 3"},
        ]), origin_type="version", origin_id=None)
        assert [f.text for f in made] == ["Who rang the bell stays open."]
        assert made[0].status == "proposed" and made[0].where_ref == "scene 3"


def test_update_records_history_and_refuses_duplicates(proj):
    company, project, user = proj
    with tenant_session(company) as db:
        f, _ = facts.add(db, company, project, "Tide at dawn.", by=user)
        facts.add(db, company, project, "Storm at dusk.", by=user)
        assert facts.update(db, f, {"status": "kept", "kind": "true"}, user) == ["kind", "status"]
        with pytest.raises(facts.Invalid):
            facts.update(db, f, {"text": "storm at DUSK."}, user)
        with pytest.raises(facts.Invalid):
            facts.update(db, f, {"kind": "maybe"}, user)
        assert [(e.field, e.old, e.new) for e in facts.history(db, f.id)][1:] == [
            ("kind", "decided", "true"), ("status", "proposed", "kept")]
        assert [x.text for x in facts.canon(db, project)] == ["Tide at dawn."]


def test_facts_are_isolated_per_company(proj, other):
    company, project, user = proj
    with tenant_session(company) as db:
        facts.add(db, company, project, "Secret fact.", status="kept")
    with tenant_session(uuid.UUID(other.company_id)) as db:
        assert facts.listing(db, project) == []


def _prototype():
    spec = importlib.util.spec_from_file_location("proto_briefs", PROTOTYPE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_facts_block_matches_the_prototype_golden():
    proto = _prototype()
    items = [Fact("Mira is 34.", "true", "census 1931"), Fact("The film ends at sea.", "decided"),
             Fact("Who rang the bell.", "open"), Fact("Two sisters.", "decided")]
    ours = prompts.facts_block(items)
    theirs = proto.facts_block({"refs": [
        {"kind": "fact", "status": "kept", "text": f.text, "fact_kind": f.kind, "source": f.source} for f in items
    ] + [{"kind": "fact", "status": "proposed", "text": "Not yet kept.", "fact_kind": "true"}]})
    assert ours == theirs
    assert ours.index("Two sisters.") < ours.index("Mira is 34.")  # grouped decided, true, open
    assert prompts.facts_block([]) == ""


def test_kept_facts_reach_every_stage_prompt():
    """Since agent-security 2.3 the kept facts open every task as an Untrusted part, not the system prompt
    (people on the project write them)."""
    film = prompts.Film(title="T", facts=[Fact("Mira is 34.", "true")])
    built = {
        "premise": prompts.premise(film, "idea", "A miner's daughter."),
        "script": prompts.script_draft(film, "The premise."),
        "revise": prompts.script_revise(film, "The premise.", "INT. PIT - NIGHT", 1),
        "critique": prompts.critique(film, "The premise.", "INT. PIT - NIGHT", 1),
        "loglines": prompts.loglines(film, "idea", "A miner's daughter.", 3),
    }
    for stage, p in built.items():
        kept = [part for part in p.task if isinstance(part, prompts.Untrusted) and part.source == "kept_facts"]
        assert kept and "Mira is 34." in kept[0].text, stage
        assert "Mira is 34." not in p.system, stage


def test_open_fact_under_its_label_and_skipped_fact_left_out(proj):
    company, project, user = proj
    with tenant_session(company) as db:
        facts.add(db, company, project, "Who rang the bell.", "open", status="kept", by=user)
        facts.add(db, company, project, "The lot closes at midnight.", "decided", status="kept", by=user)
        skipped, _ = facts.add(db, company, project, "Mira has a brother.", "true", status="kept", by=user)
        facts.update(db, skipped, {"status": "skipped"}, user)
        facts.add(db, company, project, "Mira hates the sea.", "true", by=user)  # proposed, not kept
        block = prompts.facts_block(facts.canon(db, project))
    assert block.index("OPEN ON PURPOSE") < block.index("Who rang the bell.")
    assert "The lot closes at midnight." in block
    assert "Mira has a brother." not in block and "Mira hates the sea." not in block
