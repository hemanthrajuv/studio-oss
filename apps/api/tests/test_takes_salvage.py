# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 4 through the API and the render pool: the salvage menu, and retrim / punch-in / flip as
`render.salvage` jobs that make a new take, keep the source untouched and record a zero-cost run."""
import hashlib
import pathlib
import uuid

import pytest
from sqlalchemy import select, text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from projecthelpers import activity_rows
from studio.db import owner_engine, tenant_session
from studio.db.models import Asset
from studio.generation import events
from studio.generation.models import GenerationRun
from studio.jobs.worker import Worker
from studio.media.store import get_store
from studio.takes.models import Take
from takesfixtures import make_clip, needs_ffmpeg, side_means

pytestmark = needs_ffmpeg


@pytest.fixture
def s(person, tmp_path):
    clear_queue()
    sc = scene_12b(person)
    clip = make_clip(tmp_path / "take.mp4", seconds=4.0, fps=25)
    data = clip.read_bytes()
    c, p = uuid.UUID(person.company_id), uuid.UUID(sc.project_id)
    with tenant_session(person.company_id) as db:
        aid = uuid.uuid4()
        key = f"{c}/{p}/{aid}"
        get_store().put(key, data, "video/mp4")
        db.add(Asset(id=aid, company_id=c, project_id=p, key=key, filename="12B-take1.mp4",
                     content_type="video/mp4", size=len(data), sha256=hashlib.sha256(data).hexdigest()))
        db.flush()
        t = Take(company_id=c, project_id=p, shot_id=uuid.UUID(sc.shot_id), n=1, relation="selects",
                 model_id="mock:video", provider_id="mock", media_id=aid, state="ready", duration_s=4,
                 fps=25, width=320, height=180, seed=7, motion_prompt_typed="Nell lifts the lamp")
        db.add(t)
        db.flush()
        sc.take_id, sc.media_id, sc.sha = str(t.id), str(aid), hashlib.sha256(data).hexdigest()
    return sc


def run_render(job_id):
    Worker(["render"]).run(claim_until("render", uuid.UUID(job_id)))


def take(person, take_id) -> Take:
    with tenant_session(person.company_id) as db:
        return db.get(Take, uuid.UUID(take_id))


def media_bytes(person, media_id) -> bytes:
    with tenant_session(person.company_id) as db:
        return get_store().get(db.get(Asset, uuid.UUID(str(media_id))).key)


def one_sided(person, lock_id, features):
    with owner_engine().begin() as c:
        c.execute(text("update character_locks set one_sided_features = :f where id = :i"),
                  {"f": features, "i": lock_id})


def test_menu_lists_the_built_in_ladder_with_costs(person, s):
    r = person.client.get(f"/api/takes/{s.take_id}/salvage")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["op"] for x in body["rungs"]] == ["retrim", "punch_in", "flip", "insert", "reseed", "reroll"]
    free = {x["op"]: x["cost"]["label"] for x in body["rungs"] if x["free"]}
    assert free == {"retrim": "Free", "punch_in": "Free", "flip": "Free"}
    assert body["source"]["label"] == "Built-in order"
    assert next(x for x in body["rungs"] if x["op"] == "flip")["blocked"] == []


def test_editor_retrims_without_a_quote_and_the_source_is_untouched(person, s, tmp_path):
    editor = new_member(person, "editor", "Eve")
    fired = []
    hook = events.on_output_completed(lambda kind, i: fired.append((kind, str(i))))
    try:
        r = editor.client.post(f"/api/takes/{s.take_id}/salvage/retrim", json={"in_s": 0.8, "out_s": 3.2})
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["take"]["relation"] == "retrim" and body["take"]["state"] == "queued"
        assert body["take"]["parent_take_id"] == s.take_id and body["take"]["n"] == 2
        run_render(body["job_id"])
    finally:
        events.off_output_completed(hook)
    t = take(person, body["take"]["id"])
    assert t.state == "ready" and t.media_id and float(t.duration_s) == pytest.approx(2.4, abs=0.01)
    assert t.ops["in_frame"] == 20 and t.ops["out_frame"] == 80 and t.ops["source_take_id"] == s.take_id
    assert t.seed == 7 and t.motion_prompt_typed == "Nell lifts the lamp"  # lineage carried from the source
    assert fired == [("take", str(t.id))]
    with tenant_session(person.company_id) as db:
        run = db.scalar(select(GenerationRun).where(GenerationRun.id == t.run_id))
        assert run.provider_id == "local-ffmpeg" and run.cost_usd == 0 and run.state == "succeeded"
        assert run.output_media_ids == [t.media_id] and run.quote_id is None
    src = take(person, s.take_id)
    assert src.state == "ready" and str(src.media_id) == s.media_id
    assert hashlib.sha256(media_bytes(person, s.media_id)).hexdigest() == s.sha
    rows = [a for a in activity_rows(s.project_id) if a["verb"] == "salvaged"]
    assert len(rows) == 1 and rows[0]["item_type"] == "take" and "retrim" in rows[0]["summary"]


def test_a_reviewer_cannot_salvage(person, s):
    reviewer = new_member(person, "reviewer", "Rita")
    r = reviewer.client.post(f"/api/takes/{s.take_id}/salvage/flip", json={})
    assert r.status_code == 403 and "takes.edit" in r.text
    assert reviewer.client.get(f"/api/takes/{s.take_id}/salvage").status_code == 200


def test_punch_in_warns_below_delivery_resolution(person, s):
    r = person.client.post(f"/api/takes/{s.take_id}/salvage/punch_in", json={"scale": 1.3})
    assert r.status_code == 202, r.text
    run_render(r.json()["job_id"])
    t = take(person, r.json()["take"]["id"])
    assert t.state == "ready" and (t.width, t.height) == (320, 180)
    assert t.ops["crop"] == {"x": 37, "y": 21, "w": 246, "h": 138}
    assert any("below delivery resolution" in w for w in t.warnings)


def test_flip_mirrors_the_picture(person, s, tmp_path):
    r = person.client.post(f"/api/takes/{s.take_id}/salvage/flip", json={})
    assert r.status_code == 202, r.text
    run_render(r.json()["job_id"])
    t = take(person, r.json()["take"]["id"])
    out = tmp_path / "flipped.mp4"
    out.write_bytes(media_bytes(person, t.media_id))
    left, right = side_means(out)
    assert t.state == "ready" and right > 200 and left < 50


def test_flip_is_blocked_by_a_one_sided_feature_and_says_why(person, s):
    one_sided(person, s.lock_id, ["scar through the left eyebrow"])
    menu = person.client.get(f"/api/takes/{s.take_id}/salvage").json()
    [block] = next(x for x in menu["rungs"] if x["op"] == "flip")["blocked"]
    assert block["reason"] == "Nell's scar through the left eyebrow would switch sides"
    r = person.client.post(f"/api/takes/{s.take_id}/salvage/flip", json={})
    assert r.status_code == 409 and r.json()["error"] == "flip_blocked"
    assert "Nell's scar through the left eyebrow would switch sides" in r.json()["detail"]
    with tenant_session(person.company_id) as db:
        assert db.scalar(select(Take).where(Take.relation == "flip")) is None


def test_bad_ranges_and_unknown_ops_are_refused(person, s):
    base = f"/api/takes/{s.take_id}/salvage"
    assert person.client.post(f"{base}/retrim", json={"in_s": 3, "out_s": 2}).status_code == 422
    assert person.client.post(f"{base}/retrim", json={"in_s": 0, "out_s": 9}).status_code == 422
    assert person.client.post(f"{base}/retrim", json={"in_s": 0}).status_code == 422
    assert person.client.post(f"{base}/punch_in", json={}).status_code == 422
    assert person.client.post(f"{base}/reroll", json={}).status_code == 422


def test_another_company_cannot_see_or_salvage_the_take(person, other, s):
    assert other.client.get(f"/api/takes/{s.take_id}/salvage").status_code == 404
    assert other.client.post(f"/api/takes/{s.take_id}/salvage/flip", json={}).status_code == 404
