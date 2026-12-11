# SPDX-License-Identifier: AGPL-3.0-or-later
"""Asset library (4.1) and character locks (4.2)."""
import pytest

from jobhelpers import clear_queue
from peoplehelpers import new_member
from prepro import api, approve, setup_cards, upload_png, with_breakdown
from studio.llm.fake import FAKE

LOOK = "Forties, coal dust in the creases of her hands, hair pinned under a grey scarf."


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()
    clear_queue()


def new_asset(person, kind, name, project=None, tags=()):
    body = {"kind": kind, "name": name, "tags": list(tags)}
    if project:
        body["project_id"] = project["id"]
    r = person.client.post("/api/library/assets", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def names(rows):
    return [a["display_name"] for a in rows]


# ---------------------------------------------------------------- 4.1 scope, states, tags, promote

def test_reuse_a_company_character(person, fake):
    nell = new_asset(person, "character", "Nell")
    assert nell["scope"] == "company"
    a, b = person.project("A"), person.project("B")
    for p in (a, b):
        r = person.client.post(api(p, f"/assets/{nell['id']}"))
        assert r.status_code == 201, r.text
        assert "Nell" in names(person.client.get(f"/api/library/assets?project_id={p['id']}").json())
    da = person.client.get(f"/api/library/assets/{nell['id']}?project_id={a['id']}").json()
    db_ = person.client.get(f"/api/library/assets/{nell['id']}?project_id={b['id']}").json()
    assert {p["title"] for p in da["used_by"]} == {"A", "B"} and da["card"] == db_["card"]


def test_project_asset_stays_in_its_project(person, fake):
    a, b = person.project("A"), person.project("B")
    lamp = new_asset(person, "prop", "Safety lamp", a)
    assert lamp["scope"] == "project"
    assert "Safety lamp" in names(person.client.get(f"/api/library/assets?project_id={a['id']}").json())
    assert "Safety lamp" not in names(person.client.get(f"/api/library/assets?project_id={b['id']}").json())
    assert "Safety lamp" not in names(person.client.get("/api/library/assets").json())
    r = person.client.post(api(b, f"/assets/{lamp['id']}"))  # cannot be used by another project
    assert r.status_code == 404


def test_add_a_wet_state(person, fake):
    p = person.project()
    pit = new_asset(person, "location", "Pit head", p, tags=["mine"])
    r = person.client.post(f"/api/library/assets/{pit['id']}/states", json={"state": "wet"})
    assert r.status_code == 201, r.text
    wet = r.json()
    assert wet["display_name"] == "Pit head (wet)" and wet["base_asset_id"] == pit["id"] and wet["tags"] == ["mine"]
    d = person.client.get(f"/api/library/assets/{wet['id']}").json()
    assert d["pictures"] == [] and d["card_item_id"] is None and d["base"]["id"] == pit["id"]
    assert [s["id"] for s in person.client.get(f"/api/library/assets/{pit['id']}").json()["states"]] == [wet["id"]]
    assert person.client.post(f"/api/library/assets/{pit['id']}/states", json={"state": "WET"}).status_code == 409


def test_filter_by_tag_kind_and_name(person, fake):
    p = person.project()
    new_asset(person, "location", "Pit head", p, tags=["mine"])
    new_asset(person, "location", "Kitchen", p, tags=["home"])
    new_asset(person, "prop", "Pick", p, tags=["mine"])
    rows = person.client.get(f"/api/library/assets?project_id={p['id']}&tag=mine&kind=location").json()
    assert names(rows) == ["Pit head"]
    assert names(person.client.get(f"/api/library/assets?project_id={p['id']}&q=kit").json()) == ["Kitchen"]
    assert names(person.client.get(f"/api/library/assets?project_id={p['id']}&scope=project&kind=prop").json()) == ["Pick"]


def test_relink_element_to_a_company_asset_uses_its_card(person, fake):
    nell = new_asset(person, "character", "Nell")
    origin = with_breakdown(person)
    out = setup_cards(person, origin)
    mom_card = next(c for c in out["cards"] if c["key"] == "character:mom")
    # make MOM's asset company-wide under the name Nell's card would carry: relink in a second project
    project = with_breakdown(person)
    bd = person.client.get(api(project, "/breakdown")).json()
    mom = next(e for e in bd["elements"] if e["kind"] == "character" and e["key"] == "mom")
    r = person.client.post(api(project, f"/assets/{nell['id']}"))
    assert r.status_code == 201
    from studio.db import tenant_session
    from studio.preproduction.models import LibraryAsset
    import uuid
    with tenant_session(person.company_id) as db:  # Nell's card is the one made in the first project
        db.get(LibraryAsset, uuid.UUID(nell["id"])).card_item_id = uuid.UUID(mom_card["item_id"])
    r = person.client.patch(api(project, f"/breakdown/elements/{mom['id']}"), json={"asset_id": nell["id"]})
    assert r.status_code == 200, r.text
    before = len(person.client.get(f"/api/library/assets?project_id={project['id']}&kind=character").json())
    cards = setup_cards(person, project)["cards"]
    mine = next(c for c in cards if c["asset_id"] == nell["id"])
    assert mine["item_id"] == mom_card["item_id"] and mine["shared"] is True
    after = person.client.get(f"/api/library/assets?project_id={project['id']}&kind=character").json()
    assert len(after) == before + 1  # JUNE got a project asset; MOM did not get a duplicate
    assert "MOM" not in names(after)


def test_promote_keeps_history(person, fake):
    project = with_breakdown(person)
    lamp = next(c for c in setup_cards(person, project)["cards"] if c["key"] == "prop:safety-lamp")
    r = person.client.post(api(project, "/cards/prop:safety-lamp/versions"), json={"body": "# Lamp\nBrass."})
    approve(person, project, r.json()["id"])
    director = new_member(person, "director", "Dee")
    r = director.client.post(f"/api/library/assets/{lamp['asset_id']}/promote")
    assert r.status_code == 403 and r.json()["permission"] == "library.manage"
    r = person.client.post(f"/api/library/assets/{lamp['asset_id']}/promote")
    assert r.status_code == 200, r.text
    assert r.json()["scope"] == "company"
    assert "Safety lamp" in names(person.client.get("/api/library/assets").json())
    assert "Safety lamp" in names(person.client.get(f"/api/library/assets?project_id={project['id']}").json())
    d = person.client.get(f"/api/library/assets/{lamp['asset_id']}").json()
    assert d["card"]["item_id"] == lamp["item_id"] and d["card"]["approved_n"] == 1
    again = next(c for c in person.client.get(api(project, "/cards")).json()["cards"] if c["key"] == "prop:safety-lamp")
    assert again["status"] == "approved"


def test_company_asset_needs_library_manage(person, fake):
    editor = new_member(person, "editor", "Eve")
    r = editor.client.post("/api/library/assets", json={"kind": "prop", "name": "Pick"})
    assert r.status_code == 403 and r.json()["permission"] == "library.manage"
    reviewer = new_member(person, "reviewer", "Rae")
    p = person.project()
    r = reviewer.client.post("/api/library/assets", json={"kind": "prop", "name": "Pick", "project_id": p["id"]})
    assert r.status_code == 403


# ---------------------------------------------------------------- 4.2 locks

def character_with_card(person):
    project = with_breakdown(person)
    mom = next(c for c in setup_cards(person, project)["cards"] if c["key"] == "character:mom")
    r = person.client.post(api(project, "/cards/character:mom/versions"),
                           json={"body": f"# MOM\n\n## Who they are\nA wife.\n## Look\n{LOOK}\n## Wardrobe\nWool."})
    approve(person, project, r.json()["id"])
    return project, mom


def new_lock(person, asset_id, **body):
    r = person.client.post(f"/api/library/assets/{asset_id}/locks", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def judge_all(person, project, lock, verdicts):
    for i, v in enumerate(verdicts, 1):
        m = upload_png(person, project, f"t{i}.png")
        r = person.client.post(f"/api/locks/{lock['id']}/tests/{i}/image", json={"media_id": m})
        assert r.status_code == 200, r.text
        body = {"verdict": v} if v == "pass" else {"verdict": v, "note": "jaw too wide"}
        r = person.client.post(f"/api/locks/{lock['id']}/tests/{i}/verdict", json=body)
        assert r.status_code == 200, r.text
    return r.json()


def test_lock_prefilled_from_the_card_and_held_after_all_pass(person, fake):
    project, mom = character_with_card(person)
    plate = upload_png(person, project, "plate.png")
    lock = new_lock(person, mom["asset_id"], plate_media_id=plate)
    assert lock["n"] == 1 and lock["state"] == "testing" and lock["descriptor"] == LOOK
    assert [t["purpose"] for t in lock["tests"]] == ["Front close-up", "Three-quarter medium", "Profile",
                                                     "Full figure in motion", "Wide with a small face"]
    assert person.client.get(f"/api/library/assets/{mom['asset_id']}/lock").status_code == 404
    m = upload_png(person, project, "profile.png")
    t = person.client.post(f"/api/locks/{lock['id']}/tests/3/image", json={"media_id": m}).json()["tests"][2]
    assert (t["media_id"], t["origin"], t["verdict"]) == (m, "uploaded", "pending")
    out = judge_all(person, project, lock, ["pass"] * 5)
    assert out["state"] == "held" and out["held_at"]
    held = person.client.get(f"/api/library/assets/{mom['asset_id']}/lock").json()
    assert held["descriptor"] == LOOK and held["plate_media_id"] == plate and held["id"] == lock["id"]


def test_one_failed_test_keeps_the_lock_from_holding(person, fake):
    project, mom = character_with_card(person)
    lock = new_lock(person, mom["asset_id"], descriptor="Tall, grey scarf.")
    m = upload_png(person, project)
    person.client.post(f"/api/locks/{lock['id']}/tests/1/image", json={"media_id": m})
    r = person.client.post(f"/api/locks/{lock['id']}/tests/1/verdict", json={"verdict": "fail"})
    assert r.status_code == 422  # a fail needs a note
    out = judge_all(person, project, lock, ["pass", "pass", "fail", "pass", "pass"])
    assert out["state"] == "failed" and out["notes"] == ["Profile: jaw too wide"]
    assert person.client.get(f"/api/library/assets/{mom['asset_id']}/lock").status_code == 404


def test_new_held_lock_supersedes_and_versions_never_change(person, fake):
    project, mom = character_with_card(person)
    v1 = new_lock(person, mom["asset_id"], descriptor="Version one.")
    judge_all(person, project, v1, ["pass"] * 5)
    v2 = new_lock(person, mom["asset_id"], descriptor="Version two.")
    assert v2["n"] == 2
    locks = person.client.get(f"/api/library/assets/{mom['asset_id']}/locks").json()
    assert [(x["n"], x["descriptor"], x["state"]) for x in locks] == [(1, "Version one.", "held"),
                                                                      (2, "Version two.", "testing")]
    judge_all(person, project, v2, ["pass"] * 5)
    locks = person.client.get(f"/api/library/assets/{mom['asset_id']}/locks").json()
    assert [x["state"] for x in locks] == ["superseded", "held"]
    assert person.client.get(f"/api/library/assets/{mom['asset_id']}/lock").json()["descriptor"] == "Version two."
    r = person.client.post(f"/api/locks/{v1['id']}/tests/1/image", json={"media_id": upload_png(person, project)})
    assert r.status_code == 409  # a superseded version is closed


def test_locks_are_for_characters_and_verdicts_need_an_image(person, fake):
    project = person.project()
    lamp = new_asset(person, "prop", "Lamp", project)
    r = person.client.post(f"/api/library/assets/{lamp['id']}/locks", json={"descriptor": "brass"})
    assert r.status_code == 422
    nell = new_asset(person, "character", "Nell", project)
    r = person.client.post(f"/api/library/assets/{nell['id']}/locks", json={})
    assert r.status_code == 422  # no card to prefill from and no descriptor
    lock = new_lock(person, nell["id"], descriptor="Small.")
    r = person.client.post(f"/api/locks/{lock['id']}/tests/1/verdict", json={"verdict": "pass"})
    assert r.status_code == 409 and r.json()["error"] == "no_image"


# ---------------------------------------------------------------- media of another project is refused

def other_projects_picture(person):
    return upload_png(person, person.project("Elsewhere"), "secret.png")


def assert_refused(r):
    assert r.status_code == 422 and r.json()["detail"] == "That file is not a picture in this workspace.", r.text


def test_cover_from_another_project_is_refused(person, fake):
    p = person.project()
    pit = new_asset(person, "location", "Pit head", p)
    assert_refused(person.client.patch(f"/api/library/assets/{pit['id']}",
                                       json={"cover_media_id": other_projects_picture(person)}))
    ok = upload_png(person, p)
    r = person.client.patch(f"/api/library/assets/{pit['id']}", json={"cover_media_id": ok})
    assert r.status_code == 200 and r.json()["cover_media_id"] == ok


def test_plate_from_another_project_is_refused(person, fake):
    p = person.project()
    nell = new_asset(person, "character", "Nell", p)
    assert_refused(person.client.post(f"/api/library/assets/{nell['id']}/locks",
                                      json={"descriptor": "Small.", "plate_media_id": other_projects_picture(person)}))


def test_test_image_from_another_project_is_refused(person, fake):
    p = person.project()
    nell = new_asset(person, "character", "Nell", p)
    lock = new_lock(person, nell["id"], descriptor="Small.")
    assert_refused(person.client.post(f"/api/locks/{lock['id']}/tests/1/image",
                                      json={"media_id": other_projects_picture(person)}))


def test_company_asset_takes_pictures_only_from_projects_using_it(person, fake):
    nell = new_asset(person, "character", "Nell")
    using = person.project("Using")
    person.client.post(api(using, f"/assets/{nell['id']}"))
    lock = new_lock(person, nell["id"], descriptor="Small.")
    assert_refused(person.client.post(f"/api/locks/{lock['id']}/tests/1/image",
                                      json={"media_id": other_projects_picture(person)}))
    r = person.client.post(f"/api/locks/{lock['id']}/tests/1/image", json={"media_id": upload_png(person, using)})
    assert r.status_code == 200, r.text
