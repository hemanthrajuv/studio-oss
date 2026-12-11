# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shots and storyboard (5.1-5.5): shots from approved scene cards, one action per shot and split,
complexity that follows edits, needs a look after a newer scene card, and reorder."""
import copy

import pytest

from jobhelpers import clear_queue
from peoplehelpers import new_member
from prepro import (DATA, api, approve, approved_scene_card, data, draft, plan, scene_data, setup_cards, upload_png,
                    with_breakdown)
from studio.llm.fake import FAKE


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()
    clear_queue()


def from_cards(person, project, expect=200):
    r = person.client.post(api(project, "/shots/from-cards"))
    assert r.status_code == expect, r.text
    return r.json()


def shots(person, project):
    r = person.client.get(api(project, "/shots"))
    assert r.status_code == 200, r.text
    return r.json()


def revisions(person, shot_id):
    r = person.client.get(f"/api/shots/{shot_id}/revisions")
    assert r.status_code == 200, r.text
    return r.json()


def by_code(rows):
    return {s["code"]: s for s in rows}


def project_with_scene_1(person, plans=None, bd=None):
    project = with_breakdown(person, bd)
    setup_cards(person, project)
    vid = approved_scene_card(person, project, "1", plans)
    return project, vid


# ---------------------------------------------------------------- 5.1 shots from cards

def test_shots_from_an_approved_scene_card(person, fake):
    project, vid = project_with_scene_1(person)
    out = from_cards(person, project)
    assert [s["code"] for s in out["created"]] == ["1A", "1B", "1C"]
    assert out["waiting"] == ["Scene 2"] or "2" in out["waiting"][0]
    a = out["created"][0]
    assert (a["action"], a["size"], a["lens_mm"], a["seconds"], a["move"]) == \
           ("Mom lifts the lamp (1A)", "medium", 35.0, 4.0, "static")
    assert a["scene_element_id"] and a["beat_key"] == "1A" and a["status"] == "planned" and a["slot"] == "empty"
    assert [s["code"] for s in shots(person, project)] == ["1A", "1B", "1C"]
    again = from_cards(person, project)
    assert again["created"] == []  # idempotent: a beat with a shot gets no second shot
    assert [r["reason"] for r in revisions(person, a["id"])] == ["create"]


def test_hand_made_shot_and_edits_are_revisions(person, fake):
    project, _ = project_with_scene_1(person)
    r = person.client.post(api(project, "/shots"), json={"code": "1A", "action": "Insert: the lamp", "seconds": 2})
    assert r.status_code == 201, r.text
    hand = r.json()
    assert from_cards(person, project)["created"][0]["code"] != "1A"  # a code in use is not reused
    for size in ("close-up", "wide", "medium"):
        r = person.client.patch(f"/api/shots/{hand['id']}", json={"size": size})
        assert r.status_code == 200, r.text
    revs = revisions(person, hand["id"])
    assert [x["reason"] for x in revs] == ["create", "edit", "edit", "edit"]
    assert revs[-1]["before"]["size"] == "wide" and revs[-1]["after"]["size"] == "medium"
    archived = person.client.post(f"/api/shots/{hand['id']}/archive").json()
    assert archived["archived_at"] and hand["id"] not in [s["id"] for s in shots(person, project)]
    assert revisions(person, hand["id"])[-1]["reason"] == "archive"


def test_reviewer_cannot_change_shots(person, fake):
    project, _ = project_with_scene_1(person)
    shot = from_cards(person, project)["created"][0]
    rae = new_member(person, "reviewer", "Rae")
    assert rae.client.get(f"/api/shots/{shot['id']}").status_code == 200
    for r in (rae.client.patch(f"/api/shots/{shot['id']}", json={"size": "wide"}),
              rae.client.post(api(project, "/shots/from-cards")),
              rae.client.post(api(project, "/shots/order"),
                              json={"scene_element_id": shot["scene_element_id"], "shot_ids": [shot["id"]]})):
        assert r.status_code == 403 and r.json()["permission"] == "content.edit", r.text


# ---------------------------------------------------------------- 5.2 one action per shot

def test_two_actions_warn_and_split(person, fake):
    action = "Nell lifts the lamp and then turns to the tunnel"
    project, _ = project_with_scene_1(person, [plan("1A", action=action, seconds=6), plan("1B"), plan("1C")])
    rows = by_code(from_cards(person, project)["created"])
    a = rows["1A"]
    assert a["one_action_warning"] and "2 actions" in a["one_action_warning"]
    assert rows["1B"]["one_action_warning"] is None
    r = person.client.post(f"/api/shots/{a['id']}/split")
    assert r.status_code == 200, r.text
    first, second = r.json()["shots"]
    assert (first["code"], first["action"], first["seconds"]) == ("1A", "Nell lifts the lamp", 3.0)
    assert (second["code"], second["action"], second["seconds"]) == ("1A.2", "Nell turns to the tunnel", 3.0)
    assert first["one_action_warning"] is None and second["one_action_warning"] is None
    assert [s["code"] for s in shots(person, project)] == ["1A", "1A.2", "1B", "1C"]
    assert revisions(person, first["id"])[-1]["reason"] == "split"
    assert revisions(person, second["id"])[0]["after"]["split_from"] == "1A"
    assert revisions(person, rows["1B"]["id"])[-1]["reason"] == "reorder"  # later shots made room


def test_a_single_action_has_nothing_to_split(person, fake):
    project, _ = project_with_scene_1(person)
    shot = from_cards(person, project)["created"][0]
    r = person.client.post(f"/api/shots/{shot['id']}/split")
    assert r.status_code == 409 and r.json()["error"] == "one_action"


# ---------------------------------------------------------------- 5.3 complexity

def both_tracked():
    bd = copy.deepcopy(DATA)
    for c in bd["cast"]:
        c["tracked"] = True
    return bd


def test_hard_shot_and_score_follows_edits(person, fake):
    hard = plan("1B", action="Mom and June face each other across the table", move="dolly in", seconds=8)
    project, _ = project_with_scene_1(person, [plan("1A"), hard, plan("1C")], bd=both_tracked())
    shot = by_code(from_cards(person, project)["created"])["1B"]
    assert shot["complexity_band"] == "hard", shot
    assert {"tracked_faces", "move", "dialogue", "long"} <= set(shot["complexity_factors"])
    before = shot["complexity"]
    r = person.client.patch(f"/api/shots/{shot['id']}", json={"move": "static"})
    assert r.status_code == 200, r.text
    after = r.json()["shot"]
    assert after["complexity"] < before and "move" not in after["complexity_factors"]
    rev = revisions(person, shot["id"])[-1]
    assert rev["reason"] == "edit"
    assert rev["before"]["move"] == "dolly in" and rev["after"]["move"] == "static"
    assert rev["before"]["complexity"] == before and rev["after"]["complexity"] == after["complexity"]


# ---------------------------------------------------------------- 5.4 needs a look

def test_newer_scene_card_flags_shots_to_accept_or_dismiss(person, fake):
    project, v1 = project_with_scene_1(person)
    rows = by_code(from_cards(person, project)["created"])
    plans = [plan("1A", size="close-up", lens_mm=85), plan("1B", move="push in"), plan("1C")]
    v2 = draft(person, project, "scene:1", data=scene_data(plans))["version_id"]
    approve(person, project, v2)
    now = by_code(shots(person, project))
    assert all(now[c]["needs_look"] for c in ("1A", "1B", "1C"))
    p = person.client.get(f"/api/shots/{rows['1A']['id']}/plan").json()
    assert p["needs_look"] and p["card_n"] == 2 and p["from_n"] == 1 and p["has_plan"]
    assert {(f["field"], f["current"], f["proposed"]) for f in p["fields"]} == \
           {("size", "medium", "close-up"), ("lens_mm", 35.0, 85)}
    assert now["1A"]["size"] == "medium"  # nothing changes until a person decides
    r = person.client.post(f"/api/shots/{rows['1A']['id']}/plan/accept", json={"fields": ["size"]})
    assert r.status_code == 200, r.text
    took = r.json()["shot"]
    assert (took["size"], took["lens_mm"], took["needs_look"]) == ("close-up", 35.0, False)
    assert revisions(person, rows["1A"]["id"])[-1]["reason"] == "accept_plan"
    r = person.client.post(f"/api/shots/{rows['1B']['id']}/plan/dismiss")
    kept = r.json()["shot"]
    assert (kept["move"], kept["needs_look"]) == ("static", False)
    assert revisions(person, rows["1B"]["id"])[-1]["reason"] == "dismiss_plan"
    assert person.client.post(f"/api/shots/{rows['1B']['id']}/plan/dismiss").status_code == 409
    r = person.client.post(f"/api/shots/{rows['1C']['id']}/plan/accept")
    assert r.status_code == 200 and r.json()["shot"]["needs_look"] is False


# ---------------------------------------------------------------- 5.5 reorder and board frames

def test_reorder_shots_and_scenes(person, fake):
    project, _ = project_with_scene_1(person)
    approved_scene_card(person, project, "2")
    rows = by_code(from_cards(person, project)["created"])
    scene1 = rows["1A"]["scene_element_id"]
    r = person.client.post(api(project, "/shots/order"),
                           json={"scene_element_id": scene1, "shot_ids": [rows[c]["id"] for c in ("1C", "1A", "1B")]})
    assert r.status_code == 200, r.text
    assert [s["code"] for s in r.json()["shots"]] == ["1C", "1A", "1B", "2A", "2B"]
    director = new_member(person, "director", "Dee")
    assert [s["code"] for s in shots(director, project)] == ["1C", "1A", "1B", "2A", "2B"]  # same for everyone
    assert revisions(person, rows["1C"]["id"])[-1]["reason"] == "reorder"
    stale = person.client.post(api(project, "/shots/order"),
                               json={"scene_element_id": scene1, "shot_ids": [rows["1A"]["id"]]})
    assert stale.status_code == 409 and stale.json()["error"] == "stale_order"
    bd = person.client.get(api(project, "/breakdown")).json()
    scenes = {e["key"]: e["id"] for e in bd["elements"] if e["kind"] == "scene"}
    r = person.client.post(api(project, "/scenes/order"), json={"scene_ids": [scenes["2"], scenes["1"]]})
    assert r.status_code == 200, r.text
    assert [s["code"] for s in shots(person, project)] == ["2A", "2B", "1C", "1A", "1B"]
    assert revisions(person, rows["2A"]["id"])[-1]["reason"] == "reorder"
    rae = new_member(person, "reviewer", "Rae")
    r = rae.client.post(api(project, "/scenes/order"), json={"scene_ids": [scenes["1"], scenes["2"]]})
    assert r.status_code == 403


def test_board_frame_fills_the_slot(person, fake):
    project, _ = project_with_scene_1(person)
    shot = from_cards(person, project)["created"][0]
    other = upload_png(person, person.project("Elsewhere"))
    r = person.client.post(f"/api/shots/{shot['id']}/board-frame", json={"media_id": other})
    assert r.status_code == 422
    m = upload_png(person, project, "sketch.png")
    r = person.client.post(f"/api/shots/{shot['id']}/board-frame", json={"media_id": m})
    assert r.status_code == 200, r.text
    s = r.json()["shot"]
    assert (s["board_frame_media_id"], s["slot"], s["status"]) == (m, "board_frame", "boarded")
    assert revisions(person, shot["id"])[-1]["reason"] == "board_frame"
