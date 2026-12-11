# SPDX-License-Identifier: AGPL-3.0-or-later
"""7.1: shot references seeded from the beat, a role on every reference, duplicate flags, model limits."""
import uuid

from genshothelpers import kept_picture, media, picture, scene_12b
from peoplehelpers import new_member
from studio.db import tenant_session
from studio.generation import shot_refs


def refs(p, shot_id, **params):
    r = p.client.get(f"/api/shots/{shot_id}/references", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def upload(person, s, seed, nudge=0) -> str:
    with tenant_session(person.company_id) as db:
        return str(media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), picture(seed, nudge)))


def test_dhash_distance_tells_near_identical_from_different():
    a, b, c = shot_refs.dhash(picture(2)), shot_refs.dhash(picture(2, nudge=3)), shot_refs.dhash(picture(3))
    assert shot_refs.distance(a, b) <= shot_refs.DUPLICATE_DISTANCE < shot_refs.distance(a, c)
    assert shot_refs.dhash(b"not a picture") is None


def test_seed_from_the_beat(person):
    s = scene_12b(person)
    body = refs(person, s.shot_id)
    got = [(r["source_kind"], r["role"], r["media_id"]) for r in body["references"]]
    assert got == [("lock_plate", "identity", s.plate_media), ("asset_picture", "prop", s.lamp_media)]
    nell = body["references"][0]
    assert nell["lock_id"] == s.lock_id and nell["subject_asset_id"] == s.nell_id and nell["origin"] == "seeded"
    assert "lock v2" in nell["note"]
    # Bram is in the scene but not in this beat: his plate is not proposed
    assert len(body["references"]) == 2
    # opening again does not seed twice
    assert len(refs(person, s.shot_id)["references"]) == 2


def test_role_required(person):
    s = scene_12b(person)
    m = upload(person, s, 7)
    r = person.client.post(f"/api/shots/{s.shot_id}/references", json={"media_id": m})
    assert r.status_code == 422 and r.json()["error"] == "role_required"
    assert "say what this reference carries" in r.json()["detail"].lower()
    assert person.client.post(f"/api/shots/{s.shot_id}/references",
                              json={"media_id": m, "role": "mood"}).status_code == 422
    r = person.client.post(f"/api/shots/{s.shot_id}/references", json={"media_id": m, "role": "light",
                                                                         "note": "the cold blue of the lens"})
    assert r.status_code == 201
    assert [x["role"] for x in r.json()["references"]][-1] == "light"


def test_two_identity_pictures_of_one_person_are_flagged(person):
    s = scene_12b(person)
    refs(person, s.shot_id)
    m = upload(person, s, 11)
    r = person.client.post(f"/api/shots/{s.shot_id}/references",
                           json={"media_id": m, "role": "identity", "subject_asset_id": s.nell_id})
    body = r.json()["references"]
    flagged = [x for x in body if x["duplicates"]]
    assert {x["media_id"] for x in flagged} == {s.plate_media, m}
    assert all(x["flag"] == "teaches the same thing: keep one" for x in flagged)
    assert flagged[0]["duplicates"][0]["reason"] == "same_subject"


def test_near_identical_pictures_are_flagged(person):
    s = scene_12b(person)
    refs(person, s.shot_id)
    m = upload(person, s, 2, nudge=3)  # nearly the lamp picture, sent as a style reference
    body = person.client.post(f"/api/shots/{s.shot_id}/references", json={"media_id": m, "role": "style"}).json()
    lamp = next(x for x in body["references"] if x["media_id"] == s.lamp_media)
    assert lamp["duplicates"] and lamp["duplicates"][0]["reason"] == "near_identical"


def test_model_limit_shows_what_is_sent_and_reorder(person):
    s = scene_12b(person)
    refs(person, s.shot_id)
    for seed, role in ((21, "light"), (22, "pose"), (23, "composition")):
        person.client.post(f"/api/shots/{s.shot_id}/references", json={"media_id": upload(person, s, seed), "role": role})
    body = refs(person, s.shot_id, model_id="mock:image")  # mock:image takes 4
    assert len(body["references"]) == 5 and body["limit"]["max_refs"] == 4
    order = [x["id"] for x in body["references"]]
    assert body["limit"]["sent"] == order[:4] and body["limit"]["left_out"] == order[4:]
    assert [x["sent"] for x in body["references"]] == [True, True, True, True, False]
    assert "takes 4 references; this shot has 5" in body["limit"]["message"]
    new = [order[4]] + order[:4]
    r = person.client.put(f"/api/shots/{s.shot_id}/references/order", json={"ids": new})
    assert r.status_code == 200
    body = refs(person, s.shot_id, model_id="mock:image")
    assert body["limit"]["sent"] == new[:4] and body["limit"]["left_out"] == [order[3]]
    audio = refs(person, s.shot_id, model_id="mock:audio")["limit"]  # the limit follows the model asked about
    assert audio["max_refs"] == 1 and audio["sent"] == new[:1]
    assert shot_refs.limit_warning([], None) is None  # a model with no stated limit (max_refs 0 -> None) warns of nothing


def test_reseed_keeps_the_directors_references(person):
    s = scene_12b(person)
    refs(person, s.shot_id)
    mine = upload(person, s, 31)
    person.client.post(f"/api/shots/{s.shot_id}/references", json={"media_id": mine, "role": "style"})
    with tenant_session(person.company_id) as db:  # a new kept picture of the lamp after the first seed
        kept_picture(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), uuid.UUID(s.lamp_id), picture(40),
                     "lamp, side")
    body = person.client.post(f"/api/shots/{s.shot_id}/references/seed").json()["references"]
    assert mine in {x["media_id"] for x in body} and len(body) == 4


def test_patch_delete_and_permissions(person, other):
    s = scene_12b(person)
    first = refs(person, s.shot_id)["references"][1]
    reviewer = new_member(person, "reviewer", "Rae")
    assert refs(reviewer, s.shot_id)["references"]
    assert reviewer.client.patch(f"/api/shot-references/{first['id']}", json={"note": "x"}).status_code == 403
    r = person.client.patch(f"/api/shot-references/{first['id']}", json={"role": "style", "note": "brass only"})
    assert r.status_code == 200 and r.json()["references"][1]["role"] == "style"
    assert person.client.patch(f"/api/shot-references/{first['id']}", json={"role": ""}).status_code == 422
    assert other.client.get(f"/api/shots/{s.shot_id}/references").status_code == 404
    assert other.client.delete(f"/api/shot-references/{first['id']}").status_code == 404
    assert person.client.delete(f"/api/shot-references/{first['id']}").status_code == 204
    assert len(refs(person, s.shot_id)["references"]) == 1


def _post(person, s, **body):
    return person.client.post(f"/api/shots/{s.shot_id}/references", json={"role": "style", **body})


def test_refused_media_from_another_project(person):
    s, elsewhere = scene_12b(person), scene_12b(person)  # two projects of the same workspace
    assert _post(person, s, media_id=upload(person, elsewhere, 50)).status_code == 404


def test_refused_media_that_is_not_a_picture(person):
    s = scene_12b(person)
    with tenant_session(person.company_id) as db:
        from studio.db.models import Asset
        a = Asset(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(s.project_id), key="x/y/z",
                  filename="clip.mp4", content_type="video/mp4", size=1, sha256="0" * 64)
        db.add(a)
        db.flush()
        clip = str(a.id)
    assert _post(person, s, media_id=clip).status_code == 404


def test_refused_reference_from_another_project(person):
    s, elsewhere = scene_12b(person), scene_12b(person)
    assert _post(person, s, media_id=upload(person, s, 51), reference_id=elsewhere.lamp_ref).status_code == 404


def test_refused_subject_from_another_project(person):
    s, elsewhere = scene_12b(person), scene_12b(person)
    assert _post(person, s, media_id=upload(person, s, 52), subject_asset_id=elsewhere.nell_id).status_code == 404


def test_refused_keyframe_from_another_project(person):
    from studio.generation.models import Keyframe
    s, elsewhere = scene_12b(person), scene_12b(person)
    with tenant_session(person.company_id) as db:
        k = Keyframe(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(elsewhere.project_id),
                     shot_id=uuid.UUID(elsewhere.shot_id), model_id="mock:image", provider_id="mock")
        db.add(k)
        db.flush()
        kid = str(k.id)
    assert _post(person, s, media_id=upload(person, s, 53), keyframe_id=kid).status_code == 404
    assert _post(person, s, media_id=upload(person, s, 54)).status_code == 201  # the same body, own ids: fine
