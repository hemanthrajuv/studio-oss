# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gate C (2.5): the breakdown checklist, requirement, snapshot and next steps; breakdown versions are
approved through development-stages' version routes and need a look when the script is re-approved."""
from projecthelpers import stage
from studio.preproduction.breakdown import gate  # noqa: F401  (registrations)
from studio.projects.catalog import load_checklist
from test_breakdown import SCRIPT, api, approve_and_pass, fake, run, script_version, with_script  # noqa: F401

GATE_C = ["Every beat has Shown / Said / Music / Conveys / Moves forward",
          "Iconic frame named for every beat",
          "Budgets audited with counts (runtime, faces, VO share, thesis lines)",
          "Image-first audit: every VO line the image already says is cut",
          "Music licensing decided (soundalike originals planned)"]


def past_gate_b(person):
    project, s = with_script(person, approve=False)
    approve_and_pass(person, project, s["id"], "script")
    return project, s


def tick(person, project, gate_stage, n):
    for i in range(n):
        r = person.client.put(api(project, f"/stages/{gate_stage['id']}/checks/{i}"), json={"checked": True})
        assert r.status_code == 200, r.text


def test_checklist_ships_the_prototype_items(person):
    assert load_checklist("breakdown") == GATE_C
    project = person.project()
    c = stage(person, project["id"], "breakdown")
    assert c["gate"] == "Gate C" and c["checklist"] == GATE_C


def test_pass_refused_without_an_approved_breakdown(person, fake):
    project, _ = past_gate_b(person)
    c = stage(person, project["id"], "breakdown")
    assert c["unmet"] == ["The breakdown has an approved version."]
    tick(person, project, c, 5)
    r = person.client.post(api(project, f"/stages/{c['id']}/pass"), json={})
    assert r.status_code == 409 and r.json()["error"] == "unmet", r.text
    run(person, project)  # a version that is not approved does not meet it either
    r = person.client.post(api(project, f"/stages/{c['id']}/pass"), json={})
    assert r.status_code == 409 and r.json()["unmet"] == ["The breakdown has an approved version."]


def test_open_boxes_need_approve_anyway(person, fake):
    project, s = past_gate_b(person)
    bd = run(person, project)
    v = bd["version"]
    r = person.client.post(api(project, f"/versions/{v['id']}/approve"))
    assert r.status_code == 200, r.text
    c = stage(person, project["id"], "breakdown")
    assert c["unmet"] == []
    tick(person, project, c, 3)
    r = person.client.post(api(project, f"/stages/{c['id']}/pass"), json={})
    assert r.status_code == 409 and r.json()["error"] == "open_checks"
    r = person.client.post(api(project, f"/stages/{c['id']}/pass"),
                           json={"anyway": True, "reason": "Licensing call is next week"})
    assert r.status_code in (200, 201), r.text
    c = stage(person, project["id"], "breakdown")
    assert c["state"] == "passed"
    p = c["passes"][0]  # newest first
    assert p["anyway"] is True and p["open_checks"] == GATE_C[3:]
    assert p["reason"] == "Licensing call is next week" and p["passed_by"]
    assert set(p["approved_versions"].values()) == {v["id"], s["id"]}


def test_script_reapproved_marks_the_breakdown_needs_a_look(person, fake):
    project, s = past_gate_b(person)
    v = run(person, project)["version"]
    c = stage(person, project["id"], "breakdown")
    tick(person, project, c, 5)
    r = person.client.post(api(project, f"/versions/{v['id']}/approve?pass_gate=true"))
    assert r.status_code == 200 and r.json()["gate"]["passed"] is True, r.text
    assert person.client.get(api(project, "/breakdown")).json()["status"] == "approved"

    s2 = script_version(person, project, SCRIPT + "\nFADE OUT.\n")
    assert person.client.post(api(project, f"/versions/{s2['id']}/approve")).status_code == 200
    bd = person.client.get(api(project, "/breakdown")).json()
    assert bd["status"] == "needs_a_look" and bd["approved_version_id"] == v["id"]
    assert "script v2 is approved now" in bd["needs_a_look_reason"]
    c = stage(person, project["id"], "breakdown")
    assert c["needs_look"] and c["state"] == "needs_look"
    assert c["unmet"] and c["unmet"][0].startswith("The breakdown needs a look: Breakdown v1 was drawn from script v1")

    # a new run from the new script and its approval clear it
    v2 = run(person, project)["version"]
    assert person.client.post(api(project, f"/versions/{v2['id']}/approve")).status_code == 200
    assert stage(person, project["id"], "breakdown")["unmet"] == []
    assert person.client.get(api(project, "/breakdown")).json()["status"] == "approved"


def test_next_steps(person, fake):
    from studio.db import tenant_session
    from studio.db.models import Project
    from studio.projects import registry
    project, s = with_script(person, approve=False)

    def steps():
        with tenant_session(person.company_id) as db:
            return [x.text for x in registry.steps(db, db.get(Project, project["id"]), "breakdown", None)]

    assert steps() == ["Approve the script first"]
    assert person.client.post(api(project, f"/versions/{s['id']}/approve")).status_code == 200
    assert steps() == ["Run the breakdown"]
    v = run(person, project)["version"]
    assert steps() == ["Review breakdown v1"]
    assert person.client.post(api(project, f"/versions/{v['id']}/approve")).status_code == 200
    assert steps() == []


def test_estimate_quotes_a_breakdown_run(person, fake):
    project, _ = with_script(person, approve=False)
    r = person.client.get(api(project, "/writing/estimate?action=breakdown"))
    assert r.status_code == 409 and r.json()["error"] == "script_not_approved"
    project, _ = with_script(person)
    r = person.client.get(api(project, "/writing/estimate?action=breakdown"))
    assert r.status_code == 200, r.text
    assert r.json()["input_chars"] > len(SCRIPT)


def test_breakdown_versions_list(person, fake):
    project, _ = with_script(person)
    assert person.client.get(api(project, "/breakdown/versions")).json() == []
    v1 = run(person, project)["version"]
    mom = next(e for e in person.client.get(api(project, "/breakdown")).json()["elements"] if e["key"] == "mom")
    person.client.patch(api(project, f"/breakdown/elements/{mom['id']}"), json={"data": {"name": "Nell"}})
    assert person.client.post(api(project, f"/versions/{v1['id']}/approve")).status_code == 200
    rows = person.client.get(api(project, "/breakdown/versions")).json()
    assert [(r["n"], r["role"], r["approved"], r["by_model"]) for r in rows] == [
        (1, "draft", True, True), (2, "hand", False, False)]
    assert rows[1]["by_user"]
