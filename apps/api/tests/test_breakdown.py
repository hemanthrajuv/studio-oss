# SPDX-License-Identifier: AGPL-3.0-or-later
"""The breakdown (2.2-2.4): job from the approved script, line links, merge on re-run, element routes."""
import copy
import json
from pathlib import Path

import pytest

from jobhelpers import clear_queue, job_row, wait_for
from projecthelpers import stage
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from studio.preproduction.breakdown.service import JOB

FIX = Path(__file__).parent / "fixtures" / "preproduction"
SCRIPT = (FIX / "script.fountain").read_text()
DATA = json.loads((FIX / "breakdown.json").read_text())


def api(project, tail):
    return f"/api/projects/{project['id']}{tail}"


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    FAKE.reply(JOB, data=copy.deepcopy(DATA))
    yield FAKE
    FAKE.reset()
    clear_queue()


def approve_and_pass(person, project, vid, kind):
    gate = stage(person, project["id"], kind)
    for i in range(len(gate["checklist"])):
        person.client.put(api(project, f"/stages/{gate['id']}/checks/{i}"), json={"checked": True})
    r = person.client.post(api(project, f"/versions/{vid}/approve?pass_gate=true"))
    assert r.status_code == 200 and r.json()["gate"]["passed"] is True, r.text


def script_version(person, project, body=SCRIPT):
    r = person.client.post(api(project, "/items/script/versions"), json={"body": body})
    assert r.status_code == 201, r.text
    return r.json()


def with_script(person, approve=True):
    """A project past Gate A with the fixture script as a version (approved unless told not to)."""
    project = person.project("The Lamp")
    assert person.client.post(api(project, "/writing/start"),
                              json={"entry": "idea", "text": "Lamp", "brief": ""}).status_code == 201
    r = person.client.post(api(project, "/items/premise/versions"), json={"body": "A wife carries a lamp."})
    approve_and_pass(person, project, r.json()["id"], "premise")
    s = script_version(person, project)
    if approve:
        assert person.client.post(api(project, f"/versions/{s['id']}/approve")).status_code == 200
    return project, s


def run(person, project, expect="succeeded"):
    r = person.client.post(api(project, "/breakdown/runs"), json={})
    assert r.status_code == 202, r.text
    job = r.json()
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job["id"]).state in ("succeeded", "failed"), timeout=30)
    row = job_row(person, job["id"])
    assert row.state == expect, row.error
    return person.client.get(api(project, "/breakdown")).json()


def element(bd, kind, key):
    return next(e for e in bd["elements"] if e["kind"] == kind and e["key"] == key)


def test_run_writes_a_version_with_line_links(person, fake):
    project, s = with_script(person)
    bd = run(person, project)
    v = bd["version"]
    assert v["n"] == 1 and v["by_model"] and bd["status"] == "review"
    assert v["based_on"] and s["id"] in v["based_on"].values()
    assert "# Breakdown — The Lamp" in v["body"] and "| 1A |" in v["body"]
    beat = element(bd, "beat", "1A")
    assert (beat["line_start"], beat["line_end"]) == (5, 7) and beat["script_version_id"] == s["id"]
    assert beat["data"]["iconic_frame"].startswith("The lamp centred")
    assert element(bd, "character", "mom")["line_start"] == 5
    assert element(bd, "scene", "2")["parent_key"] == "1" and element(bd, "beat", "2B")["parent_key"] == "2"
    beats = [b for a in v["data"]["acts"] for sc in a["scenes"] for b in sc["beats"]]
    assert [b["id"] for b in beats] == ["1A", "1B", "1C", "2A", "2B"]
    assert all(b["shown"] and b["iconic_frame"] and b["seconds"] for b in beats)
    assert set(v["data"]["budgets"]) >= {"runtime_seconds", "tracked_faces", "vo_share_percent",
                                         "thesis_lines", "longest_despair_chain"}
    assert "approved_script" in fake.calls[-1].prompt and " 3| INT. KITCHEN" in fake.calls[-1].prompt


def test_no_approved_script(person, fake):
    project, _ = with_script(person, approve=False)
    r = person.client.post(api(project, "/breakdown/runs"), json={})
    assert r.status_code == 409 and r.json()["detail"] == "Approve the script first."
    assert fake.calls == []


def test_out_of_range_link_is_dropped_and_audited(person, fake):
    data = copy.deepcopy(DATA)
    data["acts"][0]["scenes"][1]["beats"][1]["script_lines"] = [23, 99]
    data["props"][1]["first_line"] = 40
    fake.reply(JOB, data=data)
    project, _ = with_script(person)
    bd = run(person, project)
    b = element(bd, "beat", "2B")
    assert b["line_start"] is None and b["script_version_id"] is None and b["data"]["script_lines"] is None
    assert element(bd, "prop", "winding wheel")["line_start"] is None
    assert any("Beat 2B: no script link" in a and "23–99" in a for a in bd["audit"])
    assert any("Prop Winding wheel: no script link" in a for a in bd["audit"])


def test_rename_survives_rerun_removed_prop_stays_removed_added_kept(person, fake):
    project, _ = with_script(person)
    bd = run(person, project)
    mom = element(bd, "character", "mom")
    r = person.client.patch(api(project, f"/breakdown/elements/{mom['id']}"), json={"data": {"name": "Nell"}})
    assert r.status_code == 200, r.text
    assert r.json()["version"]["n"] == 2 and r.json()["version"]["role"] == "hand"
    lamp = element(bd, "prop", "safety lamp")
    assert person.client.delete(api(project, f"/breakdown/elements/{lamp['id']}")).status_code == 200
    r = person.client.post(api(project, "/breakdown/elements"),
                           json={"kind": "prop", "data": {"name": "Brass tag", "why": "His number.", "first_line": 19}})
    assert r.status_code == 201, r.text
    assert r.json()["element"]["origin"] == "you" and r.json()["version"]["n"] == 4

    bd = run(person, project)
    v = bd["version"]
    assert v["n"] == 5
    nell = element(bd, "character", "mom")
    assert nell["id"] == mom["id"] and nell["data"]["name"] == "Nell" and nell["line_start"] == 5
    assert [c["name"] for c in v["data"]["cast"]] == ["Nell", "JUNE"]
    assert "Safety lamp" not in [p["name"] for p in v["data"]["props"]]
    assert element(bd, "prop", "safety lamp")["removed"] is True
    assert any("Prop Safety lamp was proposed again and stays removed" in a for a in bd["audit"])
    assert "Brass tag" in [p["name"] for p in v["data"]["props"]]
    assert "approved_script" in fake.calls[-1].prompt and "previous_breakdown" in fake.calls[-1].prompt


def test_a_new_name_below_the_threshold_is_a_new_character(person, fake):
    project, _ = with_script(person)
    first = element(run(person, project), "character", "june")
    data = copy.deepcopy(DATA)
    data["cast"][1]["name"] = "JUNEE"  # 'junee' vs 'june' scores 0.89, under 0.9
    fake.reply(JOB, data=data)
    bd = run(person, project)
    assert element(bd, "character", "junee")["id"] != first["id"]
    assert not any("matched" in a for a in bd["audit"])


def test_fuzzy_match_keeps_identity(person, fake):
    project, _ = with_script(person)
    data = copy.deepcopy(DATA)
    data["cast"][0]["name"] = "Margaret Hollins"
    fake.reply(JOB, data=data)
    first = element(run(person, project), "character", "margaret hollins")
    data["cast"][0]["name"] = "Margaret Hollin"
    fake.reply(JOB, data=data)
    bd = run(person, project)
    again = element(bd, "character", "margaret hollins")
    assert again["id"] == first["id"] and again["data"]["name"] == "Margaret Hollin"
    assert any("matched 'Margaret Hollins'" in a for a in bd["audit"])


def test_element_routes_and_counts(person, fake):
    project, s = with_script(person)
    bd = run(person, project)
    assert bd["counts"]["runtime_seconds"] == DATA["budgets"]["runtime_seconds"] == 35
    assert bd["counts"]["tracked_faces"] == DATA["budgets"]["tracked_faces"] == 1
    assert bd["counts"]["vo_share_percent"] == DATA["budgets"]["vo_share_percent"] == 50
    assert (bd["counts"]["scenes"], bd["counts"]["beats"], bd["counts"]["cast"]) == (2, 5, 2)

    # add a beat to scene 2: runtime follows
    r = person.client.post(api(project, "/breakdown/elements"), json={
        "kind": "beat", "parent_key": "2", "data": {"id": "2C", "shown": "The gate shuts.", "said": "",
                                                   "music": "silent", "conveys": "", "moves_forward": "",
                                                   "iconic_frame": "The gate", "seconds": 4,
                                                   "script_lines": [26, 26]}})
    assert r.status_code == 201, r.text
    assert r.json()["element"]["line_start"] == 26
    bd = person.client.get(api(project, "/breakdown")).json()
    assert bd["counts"]["runtime_seconds"] == 39 and bd["counts"]["beats"] == 6
    # edit: a bad line link is refused; a good one moves the link
    b = element(bd, "beat", "1A")
    r = person.client.patch(api(project, f"/breakdown/elements/{b['id']}"), json={"data": {"script_lines": [5, 40]}})
    assert r.status_code == 422
    r = person.client.patch(api(project, f"/breakdown/elements/{b['id']}"),
                            json={"data": {"seconds": 10, "script_lines": [5, 6]}})
    assert r.status_code == 200 and r.json()["element"]["line_end"] == 6
    assert r.json()["element"]["overridden"] == ["script_lines", "seconds"]
    # relink to an asset of the right kind
    jj = element(bd, "character", "june")
    from studio.db import tenant_session
    from studio.preproduction.models import LibraryAsset
    import uuid
    with tenant_session(person.company_id) as db:
        a = LibraryAsset(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project["id"]),
                         kind="character", name="June")
        p = LibraryAsset(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project["id"]),
                         kind="prop", name="Lamp")
        db.add_all([a, p])
        db.flush()
        aid, pid = str(a.id), str(p.id)
    assert person.client.patch(api(project, f"/breakdown/elements/{jj['id']}"), json={"asset_id": pid}).status_code == 422
    r = person.client.patch(api(project, f"/breakdown/elements/{jj['id']}"), json={"asset_id": aid})
    assert r.status_code == 200 and r.json()["element"]["asset_id"] == aid
    # remove a scene: its beats go with it
    sc = element(bd, "scene", "1")
    r = person.client.delete(api(project, f"/breakdown/elements/{sc['id']}"))
    assert r.status_code == 200
    bd = person.client.get(api(project, "/breakdown")).json()
    assert bd["version"]["n"] == 5 and bd["version"]["role"] == "hand"  # run, add, edit, relink, remove
    assert bd["counts"]["scenes"] == 1 and bd["counts"]["beats"] == 3
    assert bd["counts"]["runtime_seconds"] == 7 + 9 + 4
    assert person.client.delete(api(project, f"/breakdown/elements/{sc['id']}")).status_code == 409
    # every hand change is a version by this person, kept in order
    vs = person.client.get(api(project, f"/versions/{bd['version']['id']}")).json()
    assert vs["by_user"] and not vs["by_model"] and vs["kind"] == "breakdown"


def test_element_routes_need_a_breakdown_and_edit_rights(person, fake):
    from peoplehelpers import new_member, uid
    project, _ = with_script(person)
    r = person.client.post(api(project, "/breakdown/elements"), json={"kind": "prop", "data": {"name": "Tag"}})
    assert r.status_code == 409 and r.json()["error"] == "no_breakdown"
    reviewer = new_member(person, "reviewer", "Rae")
    r = reviewer.client.post(api(project, "/breakdown/runs"), json={})
    assert r.status_code == 403 and r.json()["permission"] == "content.edit"
    assert reviewer.client.get(api(project, "/breakdown")).status_code == 200
