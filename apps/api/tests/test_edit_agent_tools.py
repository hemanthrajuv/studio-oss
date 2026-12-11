# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 6.4: timeline edits as copilot and MCP tools (via copilot|mcp), with the copilot's
confirm-before-act. A copilot "tighten 12C" proposal confirmed through the endpoint makes a version labelled
copilot, and restore brings the old cut back as a newer version."""
import mcphelpers as mcp
from jobhelpers import clear_queue
from studio.agent import catalogue
from test_copilot import propose
from test_edit_timeline import Cut, v1
from tokenhelpers import issue


def test_timeline_tools_are_in_the_catalogue():
    tools = catalogue.tools()
    assert {"get_timeline", "list_timeline_versions", "get_timeline_version"} <= {
        n for n, t in tools.items() if t.kind == "read"}
    assert tools["edit_timeline"].kind == "write" and tools["restore_timeline_version"].kind == "write"
    assert "ops" in tools["edit_timeline"].input_schema["required"]


def test_copilot_tighten_12c_is_a_copilot_version_and_restore_reverses_it(person):
    clear_queue()
    cut = Cut(person)
    laid = cut.lay_out()
    before = v1(laid["doc"])["12C"]
    base = laid["version"]
    tighten = {"timeline_id": cut.tid, "base_version": base, "note": "Tighten 12C",
               "ops": [{"op": "trim", "clip": "12C", "src_out": before["src_out"] - 12, "ripple": True}]}
    [card] = propose(person, [{"tool": "edit_timeline", "args": tighten}], {"project_id": cut.project})
    assert card["status"] == "proposed" and card["summary"] == "Edit the timeline: Tighten 12C"
    assert cut.get()["version"] == base  # nothing changes before the yes

    r = person.client.post(f"/api/copilot/actions/{card['id']}/confirm")
    assert r.status_code == 200 and r.json()["status"] == "done", r.text
    now = cut.get()
    assert now["version"] == base + 1 and now["via"] == "copilot" and now["note"] == "Tighten 12C"
    after = v1(now["doc"])["12C"]
    assert after["src_out"] == before["src_out"] - 12
    assert v1(now["doc"])["13A"]["at"] == v1(laid["doc"])["13A"]["at"] - 12  # rippled
    items = person.client.get(f"/api/projects/{cut.project}/activity").json()["items"]
    assert any("(via copilot)" in e["summary"] and "edited the timeline" in e["summary"] for e in items)

    [undo] = propose(person, [{"tool": "restore_timeline_version",
                               "args": {"timeline_id": cut.tid, "version": base}}], {"project_id": cut.project})
    assert person.client.post(f"/api/copilot/actions/{undo['id']}/confirm").json()["status"] == "done"
    restored = cut.get()
    assert restored["version"] == base + 2
    assert v1(restored["doc"]) == v1(laid["doc"])


def test_mcp_edit_is_labelled_mcp_and_the_body_cannot_claim_another_via(person):
    cut = Cut(person)
    laid = cut.lay_out()
    v = issue(person, scopes=("read", "write"), name="Claude laptop")["value"]
    err, out = mcp.call(v, "edit_timeline", {"timeline_id": cut.tid, "base_version": laid["version"], "via": "editor",
                                             "ops": [{"op": "set_gain", "clip": "12C", "db": -3}]})
    assert not err and out["status"] == 201, out
    assert out["body"]["via"] == "mcp"
    r = cut.edit(cut.get()["version"], {"op": "set_gain", "clip": "12B", "db": -2}, via="copilot")
    assert r.status_code == 201 and r.json()["via"] == "editor"  # a person can't label their edit copilot
    ro = issue(person, scopes=("read",))["value"]
    err, out = mcp.call(ro, "edit_timeline", {"timeline_id": cut.tid, "base_version": cut.get()["version"],
                                              "ops": [{"op": "set_gain", "clip": "12C", "db": -1}]})
    assert err and out["status"] == 403
