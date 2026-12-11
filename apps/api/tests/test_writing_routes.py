# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing routes: start, brief, premise runs, hand edits, approval and Gate A, ideas, facts, shares
and activity (development-stages 1.3, 2.3, 3.1-3.4, 6.1)."""
import json

import pytest

from jobhelpers import clear_queue, job_row, wait_for
from peoplehelpers import new_member, uid
from projecthelpers import activity_rows, stage
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE

IDEA = "A night guard counts the cars that never come back"
SECTIONS = ["The one-sentence ache", "Send test", "Logline", "The irony engine", "The bookend", "The clip",
            "The people", "Shape", "Format and feel", "Choices I made"]
PREMISE = "\n\n".join(f"## {s}\n\nText for {s.lower()}." for s in SECTIONS)
FACTS_TAIL = "\n=== FACTS ===\n" + json.dumps([{"fact": "The lot closes at midnight.", "kind": "decided",
                                                 "where": "opening"}])


@pytest.fixture(autouse=True)
def fake():
    FAKE.reset()
    FAKE.paid = False
    clear_queue()
    yield FAKE
    FAKE.reset()
    FAKE.paid = False


def api(project, tail):
    return f"/api/projects/{project['id']}{tail}"


def start(person, project, entry="idea", text=IDEA, brief=""):
    return person.client.post(api(project, "/writing/start"), json={"entry": entry, "text": text, "brief": brief})


def run_job(person, job):
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job["id"]).state in ("succeeded", "failed"), timeout=20)
    row = job_row(person, job["id"])
    assert row.state == "succeeded", row.error
    return row.result


def run_premise(person, project, **body):
    r = person.client.post(api(project, "/premise/run"), json=body)
    assert r.status_code == 202, r.text
    return run_job(person, r.json())


# ---------------------------------------------------------------- 3.1 start and brief

def test_start_from_an_idea_and_refusals(person):
    project = person.project()
    assert start(person, project, text="   ").status_code == 422
    r = start(person, project)
    assert r.status_code == 201, r.text
    w = r.json()
    assert w["started"] and w["entry"] == "idea" and w["idea_text"] == IDEA
    assert {i["kind"]: i["status"] for i in w["items"]} == {"premise": "empty", "script": "empty"}
    assert start(person, project, entry="script", text="INT. LOT - NIGHT").status_code == 409
    assert person.client.get(api(project, "/writing")).json()["idea_text"] == IDEA


def test_start_from_a_script_makes_script_v1_pasted_by_the_person(person):
    project = person.project()
    assert start(person, project, entry="script", text="INT. LOT - NIGHT\n\nA guard counts.").status_code == 201
    vs = person.client.get(api(project, "/items/script/versions")).json()
    assert len(vs) == 1 and vs[0]["role"] == "pasted" and vs[0]["by_user"]["id"] == uid(person)
    assert vs[0]["round"] == 1 and vs[0]["colour"] == "white"


def test_brief_is_in_the_next_rendered_prompt(person, fake):
    project = person.project()
    start(person, project)
    r = person.client.patch(api(project, "/writing/brief"), json={"brief": "Set in Bengaluru, no voiceover"})
    assert r.status_code == 200 and r.json()["brief"] == "Set in Bengaluru, no voiceover"
    fake.reply("writing.premise", text=PREMISE)
    run_premise(person, project)
    # agent-security 2.3: the brief opens the task as an untrusted block, no longer in the system prompt
    assert "Set in Bengaluru, no voiceover" in fake.calls[-1].prompt
    assert "Set in Bengaluru, no voiceover" not in fake.calls[-1].system


# ---------------------------------------------------------------- 3.2 premise runs

def test_premise_draft_then_revision_with_notes_and_facts(person, fake):
    project = person.project()
    start(person, project)
    fake.reply("writing.premise", text=PREMISE + FACTS_TAIL)
    res = run_premise(person, project)
    v1 = person.client.get(api(project, f"/versions/{res['version_id']}")).json()
    assert v1["n"] == 1 and v1["by_model"] and v1["role"] == "draft"
    assert all(f"## {s}" in v1["body"] for s in SECTIONS) and "=== FACTS ===" not in v1["body"]
    assert v1["data"]["model"] and v1["lineage"]["snapshot_id"]
    proposed = person.client.get(api(project, "/facts?status=proposed")).json()
    assert [(f["text"], f["origin_type"], f["origin_id"]) for f in proposed] == [
        ("The lot closes at midnight.", "version", v1["id"])]

    note = person.client.post(api(project, f"/versions/{v1['id']}/notes"),
                              json={"text": "the ache is about grief, not guilt"})
    assert note.status_code == 201
    res2 = run_premise(person, project, from_version_id=v1["id"])
    v2 = person.client.get(api(project, f"/versions/{res2['version_id']}")).json()
    assert v2["n"] == 2 and v2["role"] == "revision"
    assert v2["lineage"]["from_n"] == 1 and v2["lineage"]["notes"][0]["text"] == "the ache is about grief, not guilt"
    assert "the ache is about grief, not guilt" in fake.calls[-1].prompt
    notes = person.client.get(api(project, f"/versions/{v1['id']}/notes")).json()
    assert notes[0]["done_by_n"] == 2
    assert len(proposed) == len(person.client.get(api(project, "/facts?status=proposed")).json())  # no duplicate


def test_premise_drawn_from_a_pasted_script(person, fake):
    project = person.project()
    start(person, project, entry="script", text="INT. LOT - NIGHT\n\nA guard counts the cars.")
    script_v1 = person.client.get(api(project, "/items/script/versions")).json()[0]
    fake.reply("writing.premise", text=PREMISE)
    res = run_premise(person, project)
    v = person.client.get(api(project, f"/versions/{res['version_id']}")).json()
    assert v["lineage"]["script_version_id"] == script_v1["id"] and v["lineage"]["script_n"] == 1
    assert "A guard counts the cars." in fake.calls[-1].prompt

def test_paid_run_needs_a_ceiling(person, fake):
    project = person.project()
    start(person, project)
    fake.paid = True
    r = person.client.post(api(project, "/premise/run"), json={})
    assert r.status_code == 422 and r.json()["error"] == "cost_ceiling_required"
    est = r.json()["estimate"]
    assert est["included"] is False and est["cost_usd"] > 0
    assert person.client.get(api(project, "/writing/estimate?action=premise")).json() == est
    r = person.client.post(api(project, "/premise/run"), json={"max_cost_usd": 0.001})
    assert r.status_code == 409 and r.json()["error"] == "cost_ceiling_exceeded"
    assert person.client.post(api(project, "/premise/run"), json={"max_cost_usd": est["cost_usd"]}).status_code == 202
    fake.paid = False
    assert person.client.get(api(project, "/writing/estimate?action=premise")).json()["included"] is True


# ---------------------------------------------------------------- 3.3 hand edit, approve, Gate A

def test_hand_edit_approve_and_solo_pass(person):
    project = person.project()
    start(person, project)
    r = person.client.post(api(project, "/items/premise/versions"), json={"body": PREMISE})
    assert r.status_code == 201 and r.json()["role"] == "hand" and r.json()["by_user"]["id"] == uid(person)
    v1 = r.json()
    v2 = person.client.post(api(project, "/items/premise/versions"), json={"body": PREMISE + "\nMore."}).json()
    assert v2["n"] == 2 and person.client.get(api(project, f"/versions/{v1['id']}")).json()["body"] == PREMISE + "\n"

    gate_a = stage(person, project["id"], "premise")
    assert gate_a["unmet"] == ["The premise has an approved version."]
    r = person.client.post(api(project, f"/versions/{v2['id']}/approve?pass_gate=true"))
    assert r.status_code == 200 and r.json()["approved"]
    assert r.json()["gate"]["passed"] is False and r.json()["gate"]["error"] == "open_checks"
    assert stage(person, project["id"], "premise")["unmet"] == []
    for i in range(len(gate_a["checklist"])):
        person.client.put(api(project, f"/stages/{gate_a['id']}/checks/{i}"), json={"checked": True})
    r = person.client.post(api(project, f"/versions/{v1['id']}/approve?pass_gate=true"))
    assert r.json()["gate"]["passed"] is True
    w = person.client.get(api(project, "/writing")).json()
    premise_item = next(i for i in w["items"] if i["kind"] == "premise")
    assert premise_item["approved_n"] == 1 and premise_item["status"] == "review"  # v2 is newer than approved
    assert stage(person, project["id"], "premise")["state"] == "passed"


def test_script_approval_needs_gate_a(person):
    project = person.project()
    start(person, project, entry="script", text="INT. LOT - NIGHT")
    v = person.client.get(api(project, "/items/script/versions")).json()[0]
    r = person.client.post(api(project, f"/versions/{v['id']}/approve"))
    assert r.status_code == 409 and r.json()["error"] == "gate_closed"


# ---------------------------------------------------------------- 3.4 ideas

def test_ideas_generate_edit_choose(person, fake):
    project = person.project()
    start(person, project)
    fake.reply("writing.loglines", data={"loglines": [f"Logline {i}" for i in range(5)]})
    r = person.client.post(api(project, "/ideas/generate"), json={"count": 5})
    assert r.status_code == 202
    run_job(person, r.json())
    cards = person.client.get(api(project, "/ideas")).json()
    assert len(cards) == 5 and all(c["by_model"] and c["model"] for c in cards)

    a, b = cards[0], cards[1]
    r = person.client.patch(api(project, f"/ideas/{a['id']}"), json={"text": "A guard must count or lose the lot"})
    assert r.json()["by_user"]["id"] == uid(person)
    hist = person.client.get(api(project, f"/ideas/{a['id']}/history")).json()
    assert [h["action"] for h in hist] == ["created", "edited"] and hist[1]["old_text"] == "Logline 0"

    assert person.client.post(api(project, f"/ideas/{a['id']}/choose")).json()["chosen"]
    assert person.client.post(api(project, f"/ideas/{b['id']}/choose")).json()["chosen"]
    assert [c["id"] for c in person.client.get(api(project, "/ideas")).json() if c["chosen"]] == [b["id"]]
    assert person.client.post(api(project, f"/ideas/{b['id']}/vote")).json()["votes"] == 1

    fake.reply("writing.premise", text=PREMISE)
    run_premise(person, project)
    assert "Logline 1" in fake.calls[-1].prompt


# ---------------------------------------------------------------- 6.1 facts

def test_fact_routes(person):
    project = person.project()
    r = person.client.post(api(project, "/facts"), json={"text": "Mira is 34 in act one", "kind": "maybe"})
    assert r.status_code == 422
    r = person.client.post(api(project, "/facts"), json={"text": "Mira is 34 in act one", "where": "scene 2"})
    assert r.status_code == 201 and r.json()["status"] == "kept" and r.json()["created_by"]["id"] == uid(person)
    fid = r.json()["id"]
    again = person.client.post(api(project, "/facts"), json={"text": "  MIRA is 34 in act one "})
    assert again.status_code == 200 and again.json()["id"] == fid
    r = person.client.patch(api(project, f"/facts/{fid}"), json={"text": "Mira is 35 in act one", "kind": "true"})
    assert r.status_code == 200 and r.json()["kind"] == "true"
    hist = person.client.get(api(project, f"/facts/{fid}/history")).json()
    assert ("text", "Mira is 34 in act one", "Mira is 35 in act one") in [(h["field"], h["old"], h["new"]) for h in hist]
    assert all(h["by"]["id"] == uid(person) for h in hist)


# ---------------------------------------------------------------- 1.3 shares and activity

def test_client_reads_shared_version_only(person):
    client = new_member(person, "client", "Cleo")
    project = person.project("Shared film")
    person.client.post(api(project, "/members"), json={"user_id": uid(client), "role": "client"})
    start(person, project)
    v1 = person.client.post(api(project, "/items/premise/versions"), json={"body": "one"}).json()
    v2 = person.client.post(api(project, "/items/premise/versions"), json={"body": "two"}).json()
    r = person.client.post(api(project, "/shares"), json={
        "user_id": uid(client), "items": [{"item_type": "premise_version", "item_id": v1["id"]}]})
    assert r.status_code in (200, 201), r.text
    assert client.client.get(api(project, f"/versions/{v1['id']}")).status_code == 200
    assert client.client.get(api(project, f"/versions/{v2['id']}")).status_code == 404
    assert [v["id"] for v in client.client.get(api(project, "/items/premise/versions")).json()] == [v1["id"]]
    assert client.client.get(api(project, "/writing")).json()["idea_text"] is None


def test_every_mutation_writes_activity(person, fake):
    project = person.project()
    count = lambda: len(activity_rows(project["id"]))  # noqa: E731
    steps = [
        lambda: start(person, project),
        lambda: person.client.patch(api(project, "/writing/brief"), json={"brief": "B"}),
        lambda: person.client.post(api(project, "/items/premise/versions"), json={"body": "one"}),
        lambda: person.client.post(api(project, "/facts"), json={"text": "F"}),
        lambda: person.client.post(api(project, "/ideas"), json={"text": "I"}),
    ]
    for step in steps:
        before = count()
        assert step().status_code in (200, 201)
        assert count() == before + 1
    v = person.client.get(api(project, "/items/premise/versions")).json()[0]
    fact = person.client.get(api(project, "/facts")).json()[0]
    idea = person.client.get(api(project, "/ideas")).json()[0]
    more = [
        lambda: person.client.post(api(project, f"/versions/{v['id']}/notes"), json={"text": "n"}),
        lambda: person.client.post(api(project, f"/versions/{v['id']}/approve")),
        lambda: person.client.post(api(project, "/items/premise/unapprove")),
        lambda: person.client.patch(api(project, f"/facts/{fact['id']}"), json={"status": "skipped"}),
        lambda: person.client.patch(api(project, f"/ideas/{idea['id']}"), json={"status": "kept"}),
        lambda: person.client.post(api(project, f"/ideas/{idea['id']}/vote")),
        lambda: person.client.post(api(project, f"/ideas/{idea['id']}/choose")),
    ]
    for step in more:
        before = count()
        assert step().status_code in (200, 201)
        assert count() == before + 1
