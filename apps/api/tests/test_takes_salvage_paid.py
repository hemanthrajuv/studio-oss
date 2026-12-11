# SPDX-License-Identifier: AGPL-3.0-or-later
"""Task 4.4: the insert shot and the paid salvage rungs. Re-seed takes a frame of the take as a keyframe and
quotes a pair from it; re-roll quotes a pair from the take's keyframe with new seeds. Both go through the
same quote path as any pair (mock provider: free, so queued at once; with a price, they wait for a yes)."""
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import pass_gate_d, scene_12b
from jobhelpers import clear_queue
from peoplehelpers import new_member
from projecthelpers import activity_rows
from studio.db import tenant_session
from studio.generation import presets
from studio.generation.models import Keyframe
from studio.generation.providers import registry
from studio.preproduction.models import Shot
from studio.preproduction.order import film_order
from studio.takes.models import Take
from takesfixtures import make_clip, needs_ffmpeg
from videotakehelpers import (gate, keyframe, pair_with_clips, run_quote_jobs, run_render, set_shot, set_step,
                              set_video_models)


@pytest.fixture
def s(person, tmp_path):
    clear_queue()
    registry.reset()
    presets.sync()
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    gate(person, sc.project_id, False)
    set_shot(person, sc.shot_id, motion_prompt="Nell raises the lamp slowly; rain runs down the glass",
             pair_type="take_whole", seconds=4)
    sc.kid = keyframe(person, sc.project_id, sc.shot_id)
    clips = [make_clip(tmp_path / "a.mp4", seconds=4.0, fps=30), make_clip(tmp_path / "b.mp4", seconds=4.0, fps=30)]
    sc.pair_id, (sc.take_a, sc.take_b) = pair_with_clips(person, sc.project_id, sc.shot_id, sc.kid, clips,
                                                         pair_type="take_whole")
    yield sc
    registry.reset()


def codes_in_order(person, project_id) -> list[str]:
    with tenant_session(person.company_id) as db:
        return [x.code for x in film_order(db, uuid.UUID(project_id))]


def add_shot_after(person, sc, code: str) -> str:
    with tenant_session(person.company_id) as db:
        b = db.get(Shot, uuid.UUID(sc.shot_id))
        c = Shot(company_id=b.company_id, project_id=b.project_id, scene_element_id=b.scene_element_id,
                 beat_key=code, code=code, position=b.position + 1, action="Nell leaves")
        db.add(c)
        db.flush()
        return str(c.id)


# --- insert ----------------------------------------------------------------------------------------

def test_insert_shot_is_placed_after_with_the_covered_range(person, s):
    add_shot_after(person, s, "12C")
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/insert",
                           json={"in_s": 2.0, "out_s": 2.8, "action": "gloved hand on the lamp"})
    assert r.status_code == 201, r.text
    body = r.json()
    shot = body["shot"]
    assert shot["code"] == "12B-ins1" and shot["action"] == "gloved hand on the lamp"
    assert float(shot["seconds"]) == pytest.approx(0.8)
    assert body["take_id"] == s.take_a
    assert body["insert_range"] == {"take_id": s.take_a, "in_s": 2.0, "out_s": 2.8, "seconds": 0.8}
    assert codes_in_order(person, s.project_id) == ["12B", "12B-ins1", "12C"]
    with tenant_session(person.company_id) as db:
        row = db.execute(text("select insert_for_take_id, insert_range, chosen_keyframe_id, pair_type "
                              "from shots where id = :i"), {"i": shot["id"]}).one()
        assert str(row.insert_for_take_id) == s.take_a and row.insert_range["in_s"] == 2.0
        assert row.chosen_keyframe_id is None and row.pair_type == "take_whole"  # the normal keyframe path
    acts = activity_rows(s.project_id)
    assert any(a["verb"] == "salvaged" and "insert shot 12B-ins1" in a["summary"] for a in acts)
    r2 = person.client.post(f"/api/takes/{s.take_b}/salvage/insert",
                            json={"in_s": 0.5, "out_s": 1.5, "action": "the lamp flickers"})
    assert r2.status_code == 201 and r2.json()["shot"]["code"] == "12B-ins2"
    assert codes_in_order(person, s.project_id) == ["12B", "12B-ins2", "12B-ins1", "12C"]


@pytest.mark.parametrize("body, says", [
    ({"in_s": 2.0, "out_s": 9.0, "action": "x"}, "within the take"),
    ({"in_s": 2.0, "out_s": 2.0, "action": "x"}, "end after it starts"),
    ({"in_s": 2.0, "out_s": 2.1, "action": "x"}, "An insert covers"),
    ({"in_s": 2.0, "out_s": 2.8, "action": "   "}, "Say what the insert shows"),
])
def test_bad_inserts_are_refused(person, s, body, says):
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/insert", json=body)
    assert r.status_code == 422 and says in r.json()["detail"], r.text
    assert codes_in_order(person, s.project_id) == ["12B"]


def test_insert_needs_takes_edit_and_a_finished_take(person, s):
    reviewer = new_member(person, "reviewer", "Rita")
    r = reviewer.client.post(f"/api/takes/{s.take_a}/salvage/insert",
                             json={"in_s": 2.0, "out_s": 2.8, "action": "hand"})
    assert r.status_code == 403 and "takes.edit" in r.text
    with tenant_session(person.company_id) as db:
        db.get(Take, uuid.UUID(s.take_a)).state = "running"
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/insert", json={"in_s": 2.0, "out_s": 2.8, "action": "h"})
    assert r.status_code == 409 and r.json()["error"] == "take_not_ready"


# --- re-seed ---------------------------------------------------------------------------------------

@needs_ffmpeg
def test_reseed_from_1_9_s_makes_a_frame_keyframe_and_a_pair_quote(person, s):
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"t": 1.9})
    assert r.status_code == 202, r.text
    kf = r.json()["keyframe"]
    assert r.json()["quote"] is None and kf["relation"] == "last_frame" and kf["shot_id"] == s.shot_id
    early = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"keyframe_id": kf["id"]})
    assert early.status_code == 409 and early.json()["error"] == "keyframe_not_ready"
    run_render(r.json()["job_id"])
    with tenant_session(person.company_id) as db:
        k = db.get(Keyframe, uuid.UUID(kf["id"]))
        assert k.state == "ready" and k.settings["frame"] == 1.9 and k.settings["frame_info"]["frame"] == 57
        assert db.scalar(text("select source_take_id from keyframes where id = :k"), {"k": k.id}) == \
            uuid.UUID(s.take_a)
        assert db.get(Shot, uuid.UUID(s.shot_id)).chosen_keyframe_id == uuid.UUID(s.kid)  # unchanged
    q = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"keyframe_id": kf["id"]})
    assert q.status_code == 201, q.text
    body = q.json()
    assert body["started"] is True and body["quote"]["run_count"] == 2  # the mock is free: queued at once
    assert body["pair"]["keyframe_id"] == kf["id"] and body["keyframe"]["id"] == kf["id"]
    run_quote_jobs(person, body["quote"]["id"])
    with tenant_session(person.company_id) as db:
        new = db.query(Take).filter(Take.pair_id == uuid.UUID(body["pair"]["id"])).all()
        assert {t.relation for t in new} == {"reseed"} and {t.slot for t in new} == {"A", "B"}
        assert {str(t.keyframe_id) for t in new} == {kf["id"]} and all(t.state == "ready" for t in new)
    acts = activity_rows(s.project_id)
    assert any(a["verb"] == "quoted" and "re-seed 12B take 1A" in a["summary"] for a in acts)


@needs_ffmpeg
def test_paid_reseed_waits_for_a_yes(person, s):
    set_step(person, "video_draft", "mock:video", {"mock_price_usd": 0.5})
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"t": 1.0})
    run_render(r.json()["job_id"])
    q = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote",
                           json={"keyframe_id": r.json()["keyframe"]["id"]})
    assert q.status_code == 201, q.text
    assert q.json()["started"] is False and q.json()["quote"]["needs_yes"] and q.json()["quote"]["total_usd"] == 1.0
    assert jobs_of_quote(person, q.json()["quote"]["id"]) == []


@needs_ffmpeg
def test_reseed_is_gated_like_any_animate(person, s):
    gate(person, s.project_id, True)
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"t": 1.0})
    run_render(r.json()["job_id"])
    q = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote",
                           json={"keyframe_id": r.json()["keyframe"]["id"]})
    assert q.status_code == 409 and q.json()["error"] == "gate_blocked", q.text


def test_reseed_needs_exactly_one_of_t_and_keyframe(person, s):
    for body in ({}, {"t": 1.0, "keyframe_id": s.kid}):
        r = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json=body)
        assert r.status_code == 422 and "not both" in r.json()["detail"], r.text
    assert person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"t": 9}).status_code == 422


def test_reseed_only_quotes_from_a_frame_of_that_take(person, s):
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/reseed/quote", json={"keyframe_id": s.kid})
    assert r.status_code == 409 and r.json()["error"] == "not_this_take", r.text


# --- re-roll ---------------------------------------------------------------------------------------

def test_reroll_quotes_a_pair_from_the_same_keyframe_with_new_seeds(person, s):
    r = person.client.post(f"/api/takes/{s.take_a}/salvage/reroll/quote", json={"tier": "draft"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["started"] is True and body["pair"]["keyframe_id"] == s.kid
    run_quote_jobs(person, body["quote"]["id"])
    with tenant_session(person.company_id) as db:
        new = db.query(Take).filter(Take.pair_id == uuid.UUID(body["pair"]["id"])).all()
        assert {t.relation for t in new} == {"reroll"} and {str(t.keyframe_id) for t in new} == {s.kid}
        assert not {t.seed for t in new} & {7, 8}  # the source pair's seeds
        assert {t.n for t in new} == {2}
    r = person.client.post(f"/api/shots/{s.shot_id}/takes/{new[0].id}/choose")
    assert r.status_code == 200 and r.json()["saved_by"] == ["reroll"] and r.json()["reroll_count"] == 1


def test_reroll_needs_generation_run(person, s):
    reviewer = new_member(person, "reviewer", "Rita")
    r = reviewer.client.post(f"/api/takes/{s.take_a}/salvage/reroll/quote", json={})
    assert r.status_code == 403 and "generation.run" in r.text
    bad = person.client.post(f"/api/takes/{s.take_a}/salvage/reroll/quote", json={"t": 1.0})
    assert bad.status_code == 422


def test_other_company_cannot_reach_the_rungs(person, other, s):
    for path, body in ((f"/api/takes/{s.take_a}/salvage/insert", {"in_s": 1, "out_s": 2, "action": "h"}),
                       (f"/api/takes/{s.take_a}/salvage/reseed/quote", {"t": 1.0}),
                       (f"/api/takes/{s.take_a}/salvage/reroll/quote", {})):
        assert other.client.post(path, json=body).status_code == 404
