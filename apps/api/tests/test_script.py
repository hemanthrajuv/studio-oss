# SPDX-License-Identifier: AGPL-3.0-or-later
"""The script (4.1-4.3): model drafts and revisions behind Gate A, Fountain clean-up, import/export, names,
the line diff, and Gate B (requirement, snapshot {script, premise}, needs a look, next steps)."""
import uuid

import pytest

from jobhelpers import clear_queue, job_row, wait_for
from projecthelpers import stage
from studio.db import tenant_session
from studio.db.models import Project
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from studio.projects import registry
from studio.writing.script import clean_fountain, diff_lines

PREMISE = "A miner's wife counts the brass tags as the men come up, and one hook stays empty."
DRAFT = """```fountain
Title: The Twelfth Tag
Author: Model

# INT. MINE OFFICE - NIGHT

**MARA** (40s) counts the brass tags. *Eleven* hang.

MARA
One hook is empty.

---

EXT. PITHEAD - DAWN

MUSIC: a single brass band note.
```
=== CHANGES ===
- Opens on the empty hook.
- Ends on the pithead.
=== FACTS ===
[{"fact": "Twelve men went down", "kind": "decided", "where": "opening"}]
"""
CLEAN = """INT. MINE OFFICE - NIGHT

MARA (40s) counts the brass tags. Eleven hang.

MARA
One hook is empty.

EXT. PITHEAD - DAWN

MUSIC: a single brass band note.
"""


def api(project, tail):
    return f"/api/projects/{project['id']}{tail}"


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    FAKE.reply("writing.script_draft", text=DRAFT)
    FAKE.reply("writing.script_revise", text="INT. MINE OFFICE - NIGHT\n\nMara hangs Tomas's tag.\n"
                                             "=== CHANGES ===\n- The payoff is a choice.")
    yield FAKE
    FAKE.reset()
    clear_queue()


def run(person, r):
    assert r.status_code == 202, r.text
    job = r.json()
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job["id"]).state in ("succeeded", "failed"), timeout=20)
    return job_row(person, job["id"])


def start(person, project):
    r = person.client.post(api(project, "/writing/start"), json={"entry": "idea", "text": "Tags", "brief": ""})
    assert r.status_code == 201, r.text


def premise_version(person, project, body=PREMISE):
    r = person.client.post(api(project, "/items/premise/versions"), json={"body": body})
    assert r.status_code == 201, r.text
    return r.json()


def approve_and_pass(person, project, vid, kind):
    gate = stage(person, project["id"], kind)
    for i in range(len(gate["checklist"])):
        person.client.put(api(project, f"/stages/{gate['id']}/checks/{i}"), json={"checked": True})
    r = person.client.post(api(project, f"/versions/{vid}/approve?pass_gate=true"))
    assert r.status_code == 200 and r.json()["gate"]["passed"] is True, r.text


def past_gate_a(person):
    project = person.project()
    start(person, project)
    p1 = premise_version(person, project)
    approve_and_pass(person, project, p1["id"], "premise")
    return project, p1


def version(person, project, vid):
    return person.client.get(api(project, f"/versions/{vid}")).json()


# --------------------------------------------------------------------------- pure

def test_clean_fountain_strips_markdown_and_title_page():
    raw, _, _ = __import__("studio.writing.prompts", fromlist=["split_changes"]).split_changes(DRAFT)
    assert clean_fountain(raw) == CLEAN
    assert clean_fountain("```\n```") == ""
    kept = "INT. ROOM - DAY\n\n> THE END <\n\nCUT TO:\n\nMARA (V.O.)\nStill here.\n"
    assert clean_fountain(kept) == kept


def test_diff_lines_in_screenplay_order():
    a = "INT. A\n\nOne.\nTwo.\nThree.\n"
    b = "INT. A\n\nOne.\nTwo and a half.\nThree.\nFour.\n"
    ops = [(x["op"], x["text"], x["a"], x["b"]) for x in diff_lines(a, b)]
    assert ops == [("equal", "INT. A", 1, 1), ("equal", "", 2, 2), ("equal", "One.", 3, 3),
                   ("remove", "Two.", 4, None), ("add", "Two and a half.", None, 4),
                   ("equal", "Three.", 5, 5), ("add", "Four.", None, 6)]


# --------------------------------------------------------------------------- 4.1

def test_draft_before_gate_a_is_409(person, fake):
    project = person.project()
    start(person, project)
    premise_version(person, project)
    r = person.client.post(api(project, "/script/draft"), json={})
    assert r.status_code == 409 and r.json()["error"] == "gate_closed"


def test_draft_names_its_premise_and_is_plain_fountain(person, fake):
    project, p1 = past_gate_a(person)
    row = run(person, person.client.post(api(project, "/script/draft"), json={}))
    assert row.state == "succeeded", row.error
    v = version(person, project, row.result["version_id"])
    assert v["kind"] == "script" and v["role"] == "draft" and v["by_model"] is True
    assert v["body"] == CLEAN and "**" not in v["body"] and "```" not in v["body"]
    assert v["changes"] == "- Opens on the empty hook.\n- Ends on the pithead."
    assert v["lineage"]["premise_version_id"] == p1["id"] and v["lineage"]["snapshot_id"]
    assert v["based_on"] == {next(iter(v["based_on"])): p1["id"]}
    assert "approved_premise" in fake.calls[-1].prompt and PREMISE in fake.calls[-1].prompt


def test_empty_reply_fails_the_job_with_the_reply(person, fake):
    project, _ = past_gate_a(person)
    fake.reply("writing.script_draft", text="```\n```")
    row = run(person, person.client.post(api(project, "/script/draft"), json={}))
    assert row.state == "failed" and "no screenplay" in row.error


def test_revise_names_critique_and_notes_and_marks_notes_done(person, fake):
    from test_critique import REPLY
    project, _ = past_gate_a(person)
    d1 = run(person, person.client.post(api(project, "/script/draft"), json={})).result["version_id"]
    fake.reply("writing.critique", data=REPLY)
    c = run(person, person.client.post(api(project, f"/versions/{d1}/critique"), json={})).result
    for t in ("Make the band note land later.", "Name the twelfth man."):
        assert person.client.post(api(project, f"/versions/{d1}/notes"), json={"text": t}).status_code == 201
    notes = person.client.get(api(project, f"/versions/{d1}/notes")).json()
    assert len(notes) == 2
    row = run(person, person.client.post(api(project, "/script/revise"), json={"from_version_id": d1}))
    assert row.state == "succeeded", row.error
    v2 = version(person, project, row.result["version_id"])
    assert v2["role"] == "revision" and v2["n"] == 2 and v2["round"] == 3  # draft 1, critique 2, revision 3
    lin = v2["lineage"]
    assert lin["from_version_id"] == d1 and lin["critique_id"] == c["critique_id"]
    assert {n["id"] for n in lin["notes"]} == {n["id"] for n in notes}
    prompt = fake.calls[-1].prompt
    assert "critique_of_this_version" in prompt and "Name the twelfth man." in prompt
    done = person.client.get(api(project, f"/versions/{d1}/notes")).json()
    assert all(n["done_by_version_id"] == v2["id"] for n in done)


# --------------------------------------------------------------------------- 4.2

def test_hand_writing_import_export_round_trip_names_and_diff(person):
    project = person.project("The Twelfth Tag")
    start(person, project)
    hand = person.client.post(api(project, "/items/script/versions"), json={"body": CLEAN}).json()
    assert hand["role"] == "hand" and hand["kind"] == "script"  # allowed before Gate A

    r = person.client.get(api(project, f"/versions/{hand['id']}/fountain"))
    assert r.status_code == 200 and r.text == CLEAN
    assert 'filename="the-twelfth-tag-v1.fountain"' in r.headers["content-disposition"]
    imp = person.client.post(api(project, "/script/import"),
                             files={"file": ("table-read.fountain", r.content, "text/plain")})
    assert imp.status_code == 201, imp.text
    v2 = imp.json()
    assert v2["role"] == "imported" and v2["n"] == 2 and v2["name"] == "table-read"
    assert version(person, project, v2["id"])["body"] == CLEAN
    bad = person.client.post(api(project, "/script/import"), files={"file": ("x.fountain", b"\xff\xfe\x00", "text/plain")})
    assert bad.status_code == 422

    renamed = person.client.patch(api(project, f"/versions/{v2['id']}"), json={"name": "Producer cut"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Producer cut"
    assert version(person, project, v2["id"])["body"] == CLEAN
    names = {v["n"]: v["name"] for v in person.client.get(api(project, "/items/script/versions")).json()}
    assert names[2] == "Producer cut"

    v3 = person.client.post(api(project, "/items/script/versions"),
                            json={"body": CLEAN.replace("Eleven hang.", "Eleven hang. One does not.")}).json()
    d = person.client.get(api(project, f"/versions/{hand['id']}/diff/{v3['id']}")).json()
    assert (d["a"]["n"], d["b"]["n"], d["added"], d["removed"]) == (1, 3, 1, 1)
    changed = [(x["op"], x["text"]) for x in d["lines"] if x["op"] != "equal"]
    assert changed == [("remove", "MARA (40s) counts the brass tags. Eleven hang."),
                       ("add", "MARA (40s) counts the brass tags. Eleven hang. One does not.")]
    premise = premise_version(person, project)
    assert person.client.get(api(project, f"/versions/{hand['id']}/diff/{premise['id']}")).status_code == 422


# --------------------------------------------------------------------------- 4.3

def steps(person, project):
    with tenant_session(person.company_id) as db:
        p = db.get(Project, uuid.UUID(project["id"]))
        return [s.text for s in registry.steps(db, p, "script", None)]


def script_item(person, project):
    return next(i for i in person.client.get(api(project, "/writing")).json()["items"] if i["kind"] == "script")


def test_gate_b_needs_a_look_when_the_premise_is_reapproved_and_a_new_draft_clears_it(person, fake):
    from test_critique import REPLY
    project, p1 = past_gate_a(person)
    assert steps(person, project) == ["Draft the script"]
    d1 = run(person, person.client.post(api(project, "/script/draft"), json={})).result["version_id"]
    assert steps(person, project) == ["Critique draft 1"]
    fake.reply("writing.critique", data=REPLY)
    run(person, person.client.post(api(project, f"/versions/{d1}/critique"), json={}))
    assert steps(person, project) == ["Read the critique of draft 1", "Revise draft 1"]

    gate_b = stage(person, project["id"], "script")
    r = person.client.post(api(project, f"/stages/{gate_b['id']}/pass"), json={})
    assert r.status_code != 200  # requirement: an approved script version
    approve_and_pass(person, project, d1, "script")
    assert stage(person, project["id"], "script")["state"] == "passed"

    # premise v2 approved: the script and Gate B need a look, the script is unchanged
    p2 = premise_version(person, project, PREMISE + "\nThe empty hook is Tomas's.")
    assert person.client.post(api(project, f"/versions/{p2['id']}/approve")).status_code == 200
    item = script_item(person, project)
    assert item["status"] == "needs_a_look" and "premise v2 is approved now" in item["needs_a_look_reason"]
    assert stage(person, project["id"], "script")["state"] == "needs_look"
    assert steps(person, project)[0].startswith("Needs a look: Written from premise v1")
    assert version(person, project, d1)["body"] == CLEAN

    # a new draft (made from premise v2) clears the script's flag
    d2 = run(person, person.client.post(api(project, "/script/revise"), json={"from_version_id": d1})).result
    assert version(person, project, d2["version_id"])["lineage"]["premise_version_id"] == p2["id"]
    assert script_item(person, project)["status"] == "review"
    assert steps(person, project) == ["Critique draft 2"]
