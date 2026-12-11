# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 3.1: the built-in Film pipeline and template routes (list, get, version, create, clone, new version
with a base_version conflict check, archive), guarded by workflows.manage / workflows.run."""
import copy

from peoplehelpers import new_member

B = "builtin:film-pipeline"


def clone(person, **body):
    r = person.client.post("/api/workflow-templates", json={"source_id": B, **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_builtin_is_there_for_a_new_company_without_setup(person):
    r = person.client.get("/api/workflow-templates")
    assert r.status_code == 200, r.text
    first = r.json()[0]
    assert first["id"] == B and first["builtin"] and first["name"] == "Film pipeline"
    v = person.client.get(f"/api/workflow-templates/{B}/versions/1").json()
    keys = [s["key"] for s in v["definition"]["steps"]]
    assert keys == ["premise", "script", "critique", "breakdown", "cards", "references", "keyframes", "finals"]
    gates = {s["key"]: s["gate"].get("stage_gate") for s in v["definition"]["steps"] if s["gate"]["type"] == "human"}
    assert gates == {"premise": "Gate A", "script": "Gate B", "breakdown": "Gate C", "references": "Gate D"}


def test_builtin_save_is_refused_with_a_clone_offer(person):
    defn = person.client.get(f"/api/workflow-templates/{B}/versions/1").json()["definition"]
    r = person.client.post(f"/api/workflow-templates/{B}/versions", json={"base_version": 1, "definition": defn})
    assert r.status_code == 409 and r.json()["error"] == "builtin_read_only"
    assert r.json()["clone"] == {"source_id": B, "source_version": 1}


def test_clone_records_its_source_and_edits_make_new_versions(person):
    t = clone(person, name="House ad pipeline")
    assert t["source_template_id"] == B and t["source_version"] == 1 and t["latest_version"] == 1
    defn = copy.deepcopy(t["versions"][0]["definition"])
    defn["steps"][1]["model"] = "claude-sonnet-5-5"
    r = person.client.post(f"/api/workflow-templates/{t['id']}/versions",
                           json={"base_version": 1, "definition": defn, "note": "Sonnet for the script"})
    assert r.status_code == 201, r.text
    assert r.json()["version"] == 2 and r.json()["note"] == "Sonnet for the script"
    d = person.client.get(f"/api/workflow-templates/{t['id']}").json()
    assert [v["version"] for v in d["versions"]] == [1, 2]
    assert "model" not in d["versions"][0]["definition"]["steps"][1] or d["versions"][0]["definition"]["steps"][1]["model"] is None
    builtin = person.client.get(f"/api/workflow-templates/{B}/versions/1").json()["definition"]
    assert builtin["steps"][1].get("model") is None  # the built-in is unchanged


def test_stale_base_version_is_a_conflict_showing_the_latest(person):
    t = clone(person)
    defn = t["versions"][0]["definition"]
    assert person.client.post(f"/api/workflow-templates/{t['id']}/versions",
                              json={"base_version": 1, "definition": defn}).status_code == 201
    r = person.client.post(f"/api/workflow-templates/{t['id']}/versions", json={"base_version": 1, "definition": defn})
    assert r.status_code == 409 and r.json()["error"] == "version_conflict" and r.json()["latest"]["version"] == 2


def test_invalid_definition_is_refused_naming_the_step(person):
    t = clone(person)
    defn = copy.deepcopy(t["versions"][0]["definition"])
    defn["steps"][2]["kind"] = "dev.script.polish"
    r = person.client.post(f"/api/workflow-templates/{t['id']}/versions", json={"base_version": 1, "definition": defn})
    assert r.status_code == 422 and r.json()["error"] == "invalid_definition"
    assert r.json()["problems"][0]["step"] == "critique"
    assert len(person.client.get(f"/api/workflow-templates/{t['id']}").json()["versions"]) == 1


def test_new_template_from_a_definition_and_archive(person):
    defn = {"schema": "studio.workflow/1", "steps": [{"key": "premise", "kind": "dev.premise.draft"}]}
    r = person.client.post("/api/workflow-templates", json={"name": "Just a premise", "definition": defn})
    assert r.status_code == 201 and r.json()["source_template_id"] is None
    tid = r.json()["id"]
    assert person.client.post(f"/api/workflow-templates/{tid}/archive").json()["archived"] is True
    assert tid not in [t["id"] for t in person.client.get("/api/workflow-templates").json()]
    r = person.client.post(f"/api/workflow-templates/{tid}/versions", json={"base_version": 1, "definition": defn})
    assert r.status_code == 409 and r.json()["error"] == "archived"


def test_artist_gets_403_and_director_reads_but_cannot_edit(person):
    t = clone(person)
    artist = new_member(person, "artist")
    assert artist.client.get("/api/workflow-templates").status_code == 403
    r = artist.client.post("/api/workflow-templates", json={"source_id": B})
    assert r.status_code == 403 and r.json()["permission"] == "workflows.manage"
    director = new_member(person, "director")
    assert director.client.get(f"/api/workflow-templates/{t['id']}").status_code == 200
    r = director.client.post(f"/api/workflow-templates/{t['id']}/versions",
                             json={"base_version": 1, "definition": t["versions"][0]["definition"]})
    assert r.status_code == 403
    assert len(person.client.get(f"/api/workflow-templates/{t['id']}").json()["versions"]) == 1


def test_another_companys_template_is_404(person, other):
    t = clone(person)
    assert other.client.get(f"/api/workflow-templates/{t['id']}").status_code == 404
    assert other.client.get(f"/api/workflow-templates/{t['id']}/versions/1").status_code == 404
    r = other.client.post(f"/api/workflow-templates/{t['id']}/versions",
                          json={"base_version": 1, "definition": t["versions"][0]["definition"]})
    assert r.status_code == 404
    assert other.client.post("/api/workflow-templates", json={"source_id": t["id"]}).status_code == 404
