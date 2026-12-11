# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 2 (video takes): can_animate (chosen keyframe, review's gate plugged in), pair quotes with the mock
provider (takes A and B, seeds s and s+1, full lineage, output_completed per take), selects rendered into a
take with fixture clips, keep whole and choose, and last-frame / frame-grab keyframes at zero cost."""
import uuid

import pytest
from sqlalchemy import select, text

from genquotehelpers import jobs_of_quote, quote_row
from genshothelpers import pass_gate_d, scene_12b
from jobhelpers import clear_queue
from peoplehelpers import new_member
from studio.db import tenant_session
from studio.generation import events, presets
from studio.generation.models import GenerationRun, Keyframe
from studio.generation.providers import registry
from studio.preproduction.models import Shot
from studio.takes import policy
from takesfixtures import make_clip, needs_ffmpeg
from videotakehelpers import (gate, keyframe, media_sha, pair_with_clips, run_quote_jobs, run_render, set_shot,
                              set_video_models, take)


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    gate(person, sc.project_id, False)
    set_shot(person, sc.shot_id, motion_prompt="Nell raises the lamp slowly; rain runs down the glass",
             pair_type="cut_inside", seconds=4)
    yield sc
    registry.reset()


def quote(person, shot_id, **body):
    return person.client.post(f"/api/shots/{shot_id}/pairs/quote", json=body)


# --- 2.1 ------------------------------------------------------------------------------------------

def test_no_chosen_keyframe_is_refused(person, s):
    r = quote(person, s.shot_id)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "choose_a_keyframe" and "choose a keyframe first" in r.json()["detail"].lower()


def test_non_chosen_keyframe_is_refused_naming_the_chosen_one(person, s):
    keyframe(person, s.project_id, s.shot_id, n=1, seed=1)
    other = keyframe(person, s.project_id, s.shot_id, n=2, seed=2, choose=False)
    r = quote(person, s.shot_id, keyframe_id=other)
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "not_chosen_keyframe"
    assert "v2 is not 12B's chosen keyframe" in body["detail"] and "keyframe v1" in body["detail"]
    st = person.client.get(f"/api/shots/{s.shot_id}/animate", params={"keyframe_id": other}).json()
    assert st["allowed"] is False and st["refusals"][0]["error"] == "not_chosen_keyframe"


def test_a_pair_yields_takes_a_and_b_with_seeds_and_lineage(person, s):
    kid = keyframe(person, s.project_id, s.shot_id)
    fired = []
    listener = events.on_output_completed(lambda kind, i: fired.append((kind, str(i))))
    try:
        r = quote(person, s.shot_id, tier="final", seed=500)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["started"] is True  # the mock is free: queued at once
        assert body["quote"]["items"][0]["count"] == 2 and body["quote"]["run_count"] == 2
        assert body["pair"]["pair_type"] == "selects" and body["pair"]["keyframe_id"] == kid
        run_quote_jobs(person, body["quote"]["id"])
    finally:
        events.off_output_completed(listener)
    st = person.client.get(f"/api/shots/{s.shot_id}/takes").json()
    takes = {t["slot"]: t for t in st["takes"]}
    assert set(takes) == {"A", "B"} and st["take_count"] == 2
    a, b = takes["A"], takes["B"]
    assert (a["seed"], b["seed"]) == (500, 501)
    assert a["n"] == b["n"] == 1 and a["relation"] == b["relation"] == "pair" and a["tier"] == "final"
    assert a["state"] == b["state"] == "ready" and a["media_id"] and a["duration_s"]
    assert st["pairs"][0]["state"] == "ready"
    assert sorted(fired) == sorted([("take", a["id"]), ("take", b["id"])])
    lin = person.client.get(f"/api/takes/{b['id']}").json()
    assert lin["keyframe_id"] == kid and lin["keyframe"]["id"] == kid
    assert lin["motion_prompt_typed"].startswith("Nell raises the lamp")
    assert lin["motion_prompt_sent"].startswith("Nell raises the lamp")
    assert lin["prompt_parts"][0]["source_kind"] == "shot_plan"
    assert lin["references"][0]["role"] == "start_frame" and lin["references"][0]["keyframe_id"] == kid
    assert lin["model_id"] == "mock:video" and lin["provider_id"] == "mock" and lin["seed"] == 501
    assert lin["quote_id"] == body["quote"]["id"] and lin["run_id"]
    assert lin["settings"]["seconds"] == 4.0
    with tenant_session(person.company_id) as db:
        run = db.get(GenerationRun, uuid.UUID(lin["run_id"]))
        assert run.request["operation"] == "video.i2v" and run.request["seed"] == 501
        assert run.request["references"][0]["media_id"] == lin["references"][0]["media_id"]


def test_paid_pair_waits_for_a_yes(person, s):
    set_video_models(person)
    from videotakehelpers import set_step
    set_step(person, "video_draft", "mock:video", {"mock_price_usd": 0.5})
    keyframe(person, s.project_id, s.shot_id)
    r = quote(person, s.shot_id)
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    assert r.json()["started"] is False and q["needs_yes"] and q["total_usd"] == 1.0
    assert jobs_of_quote(person, q["id"]) == []
    assert person.client.get(f"/api/shots/{s.shot_id}/takes").json()["takes"] == []


def test_review_gate_plugs_into_can_animate(person, s):
    kid = keyframe(person, s.project_id, s.shot_id)
    gate(person, s.project_id, True)
    assert policy.checks()[0] == "review_gate"
    for r in (quote(person, s.shot_id), person.client.post(f"/api/keyframes/{kid}/pairs/quote")):
        assert r.status_code == 409, r.text
        assert r.json()["error"] == "gate_blocked" and r.json()["approver"]["name"]
    r = person.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201, r.text
    assert person.client.post(f"/api/keyframes/{kid}/pairs/quote").status_code == 201


def test_an_extra_check_can_be_registered(person, s):
    from studio.projects.errors import ApiError
    keyframe(person, s.project_id, s.shot_id)

    def no_mondays(ctx):
        raise ApiError(409, "closed_today", "Animation is closed today.")
    policy.register("test_closed", no_mondays, order=99)
    try:
        r = quote(person, s.shot_id)
        assert r.status_code == 409 and r.json()["error"] == "closed_today"
    finally:
        policy.unregister("test_closed")
    assert quote(person, s.shot_id).status_code == 201


# --- 2.2 ------------------------------------------------------------------------------------------

@pytest.fixture
def clips(tmp_path):
    return [make_clip(tmp_path / "a.mp4", seconds=4.0, fps=30), make_clip(tmp_path / "b.mp4", seconds=4.0, fps=30)]


@needs_ffmpeg
def test_selects_total_4_3_s_and_source_takes_unchanged(person, s, clips):
    kid = keyframe(person, s.project_id, s.shot_id)
    pid, (a, b) = pair_with_clips(person, s.project_id, s.shot_id, kid, clips)
    before = [media_sha(person, take(person, t).media_id) for t in (a, b)]
    r = person.client.put(f"/api/pairs/{pid}/selects", json={"ranges": [
        {"take_id": a, "in_s": 0.0, "out_s": 2.4}, {"take_id": b, "in_s": 2.1, "out_s": 4.0}]})
    assert r.status_code == 200, r.text
    p = r.json()
    assert [(x["slot"], x["in_s"], x["out_s"]) for x in p["selects"]] == [("A", 0.0, 2.4), ("B", 2.1, 4.0)]
    assert p["selects_total_s"] == pytest.approx(4.3)
    bad = person.client.put(f"/api/pairs/{pid}/selects", json={"ranges": [{"take_id": a, "in_s": 3.0, "out_s": 4.5}]})
    assert bad.status_code == 422 and "within take A" in bad.json()["detail"]
    r = person.client.post(f"/api/pairs/{pid}/selects/render")
    assert r.status_code == 202, r.text
    run_render(r.json()["job_id"])
    new = take(person, r.json()["take"]["id"])
    assert new.state == "ready" and new.relation == "selects" and new.pair_id == uuid.UUID(pid)
    assert float(new.duration_s) == pytest.approx(4.3, abs=1e-3)
    assert [x["slot"] for x in new.ops["selects"]] == ["A", "B"] and new.ops["total_s"] == pytest.approx(4.3)
    assert [media_sha(person, take(person, t).media_id) for t in (a, b)] == before
    assert take(person, a).state == "ready" and take(person, a).ops == {}
    with tenant_session(person.company_id) as db:
        run = db.get(GenerationRun, new.run_id)
        assert run.provider_id == "local-ffmpeg" and float(run.cost_usd) == 0 and run.quote_id is None
    lin = person.client.get(f"/api/takes/{a}").json()
    assert new.id in {uuid.UUID(x["id"]) for x in lin["later"]}


@needs_ffmpeg
def test_take_whole_choice_keeps_the_other_take(person, s, clips):
    set_shot(person, s.shot_id, pair_type="take_whole")
    kid = keyframe(person, s.project_id, s.shot_id)
    pid, (a, b) = pair_with_clips(person, s.project_id, s.shot_id, kid, clips, pair_type="take_whole")
    r = person.client.put(f"/api/pairs/{pid}/selects", json={"ranges": [{"take_id": a, "in_s": 0, "out_s": 1}]})
    assert r.status_code == 409 and r.json()["error"] == "take_whole_pair"
    r = person.client.post(f"/api/shots/{s.shot_id}/takes/{b}/choose")
    assert r.status_code == 200, r.text
    assert r.json()["saved_by"] == ["pair"] and r.json()["reroll_count"] == 0
    st = person.client.get(f"/api/shots/{s.shot_id}/takes").json()
    assert st["chosen_take_id"] == b and st["saved_by"] == ["pair"]
    takes = {t["slot"]: t for t in st["takes"]}
    assert takes["B"]["chosen"] is True and takes["A"]["chosen"] is False and takes["A"]["state"] == "ready"
    summary = person.client.get(f"/api/projects/{s.project_id}/takes/summary").json()
    assert summary[s.shot_id]["chosen_take_id"] == b and summary[s.shot_id]["take_count"] == 2


def test_choose_needs_takes_choose(person, s):
    kid = keyframe(person, s.project_id, s.shot_id)
    with tenant_session(person.company_id) as db:
        from studio.takes.models import Take, TakePair
        c, p = uuid.UUID(person.company_id), uuid.UUID(s.project_id)
        pair = TakePair(company_id=c, project_id=p, shot_id=uuid.UUID(s.shot_id), keyframe_id=uuid.UUID(kid),
                        pair_type="take_whole")
        db.add(pair)
        db.flush()
        t = Take(company_id=c, project_id=p, shot_id=uuid.UUID(s.shot_id), pair_id=pair.id, slot="A",
                 model_id="mock:video", provider_id="mock", state="ready", media_id=None)
        db.add(t)
        db.flush()
        tid = str(t.id)
    editor = new_member(person, "editor", "Eddie Editor")
    r = editor.client.post(f"/api/shots/{s.shot_id}/takes/{tid}/choose")
    assert r.status_code == 403 and r.json()["permission"] == "takes.choose"
    r = person.client.post(f"/api/shots/{s.shot_id}/takes/{tid}/choose")
    assert r.status_code == 409 and r.json()["error"] == "take_not_ready"


@needs_ffmpeg
def test_reroll_count_counts_reroll_pairs_before_the_chosen_take(person, s, clips):
    kid = keyframe(person, s.project_id, s.shot_id)
    _p1, _ = pair_with_clips(person, s.project_id, s.shot_id, kid, clips, pair_type="take_whole")
    _p2, (ra, _rb) = pair_with_clips(person, s.project_id, s.shot_id, kid, clips, pair_type="take_whole")
    with tenant_session(person.company_id) as db:
        db.execute(text("update takes set relation = 'reroll' where pair_id = :p"), {"p": _p2})
    r = person.client.post(f"/api/shots/{s.shot_id}/takes/{ra}/choose")
    assert r.status_code == 200, r.text
    assert r.json()["saved_by"] == ["reroll"] and r.json()["reroll_count"] == 1


# --- 2.3 ------------------------------------------------------------------------------------------

@needs_ffmpeg
def test_12b_gets_a_last_frame_keyframe_from_12a_chosen_take_at_zero_cost(person, s, clips):
    c, p = uuid.UUID(person.company_id), uuid.UUID(s.project_id)
    with tenant_session(person.company_id) as db:
        b = db.get(Shot, uuid.UUID(s.shot_id))
        a = Shot(company_id=c, project_id=p, scene_element_id=b.scene_element_id, beat_key="12A", code="12A",
                 position=0, keyframe_prompt="Nell climbs the stairs")
        db.add(a)
        b.position, b.keyframe_origin = 1, "previous_last_frame"
        b.chosen_keyframe_id = None
        db.flush()
        a_id = str(a.id)
    ka = keyframe(person, s.project_id, a_id)
    _pid, (ta, _tb) = pair_with_clips(person, s.project_id, a_id, ka, clips, pair_type="take_whole")
    r = person.client.post(f"/api/takes/{ta}/last-frame")
    assert r.status_code == 409 and r.json()["error"] == "not_chosen_take"
    assert person.client.post(f"/api/shots/{a_id}/takes/{ta}/choose").status_code == 200
    r = person.client.post(f"/api/takes/{ta}/last-frame")
    assert r.status_code == 202, r.text
    kf = r.json()["keyframe"]
    assert kf["shot_id"] == s.shot_id and kf["relation"] == "last_frame" and kf["state"] == "queued"
    run_render(r.json()["job_id"])
    with tenant_session(person.company_id) as db:
        k = db.get(Keyframe, uuid.UUID(kf["id"]))
        assert k.state == "ready" and k.media_id is not None and k.quote_id is None
        assert db.scalar(text("select source_take_id from keyframes where id = :k"), {"k": k.id}) == uuid.UUID(ta)
        assert k.settings["frame"] == "last" and k.settings["frame_info"]["frame"] == 119
        run = db.get(GenerationRun, k.run_id)
        assert run.provider_id == "local-ffmpeg" and float(run.cost_usd) == 0 and run.charged is False
        assert db.get(Shot, uuid.UUID(s.shot_id)).chosen_keyframe_id == k.id  # 12B starts from it
        from studio import usage  # noqa: F401 - nothing was spent
        spent = db.scalar(text("select count(*) from usage_events where ref_id like :r"), {"r": f"{run.id}%"})
        assert spent == 0


@needs_ffmpeg
def test_frame_grab_at_a_time_makes_a_keyframe_of_the_same_shot(person, s, clips):
    kid = keyframe(person, s.project_id, s.shot_id)
    _pid, (a, _b) = pair_with_clips(person, s.project_id, s.shot_id, kid, clips)
    r = person.client.post(f"/api/takes/{a}/frame", json={"t": 1.9})
    assert r.status_code == 202, r.text
    run_render(r.json()["job_id"])
    with tenant_session(person.company_id) as db:
        k = db.get(Keyframe, uuid.UUID(r.json()["keyframe"]["id"]))
        assert k.shot_id == uuid.UUID(s.shot_id) and k.state == "ready" and k.settings["frame"] == 1.9
        assert k.settings["frame_info"]["frame"] == 57
        assert db.get(Shot, uuid.UUID(s.shot_id)).chosen_keyframe_id == uuid.UUID(kid)  # nothing chosen for you
    assert person.client.post(f"/api/takes/{a}/frame", json={"t": 9}).status_code == 422


def test_quote_rows_are_take_pairs(person, s):
    keyframe(person, s.project_id, s.shot_id)
    q = quote(person, s.shot_id).json()["quote"]
    assert quote_row(person, q["id"]).purpose == "take_pair"
    with tenant_session(person.company_id) as db:
        from studio.takes.models import TakePair
        pairs = list(db.scalars(select(TakePair).where(TakePair.shot_id == uuid.UUID(s.shot_id))))
        assert len(pairs) == 1 and pairs[0].quote_id == uuid.UUID(q["id"])


def test_a_client_sees_shared_takes_without_their_lineage(person, s):
    from peoplehelpers import new_member, uid
    keyframe(person, s.project_id, s.shot_id)
    q = quote(person, s.shot_id, seed=500).json()["quote"]
    run_quote_jobs(person, q["id"])
    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert client.client.get(f"/api/shots/{s.shot_id}/takes").status_code == 404  # not shared yet
    r = person.client.post(f"/api/projects/{s.project_id}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "shot", "item_id": s.shot_id}]})
    assert r.status_code == 201, r.text
    st = client.client.get(f"/api/shots/{s.shot_id}/takes").json()
    a = next(t for t in st["takes"] if t["slot"] == "A")
    assert a["media_id"] and a["state"] == "ready"
    assert a["model_id"] == "" and a["seed"] is None and a["quote_id"] is None and a["run_id"] is None
    assert st["pairs"][0]["quote_id"] is None and st["pairs"][0]["takes"][0]["seed"] is None
    lin = client.client.get(f"/api/takes/{a['id']}").json()
    assert lin["motion_prompt_sent"] == "" and lin["references"] == [] and lin["settings"] == {}
    assert lin["keyframe"]["model_id"] == "" and lin["keyframe"]["seed"] is None
    assert client.client.get(f"/api/pairs/{st['pairs'][0]['id']}").json()["takes"][0]["model_id"] == ""
    full = person.client.get(f"/api/takes/{a['id']}").json()
    assert full["motion_prompt_sent"] and full["seed"] == 500 and full["model_id"] == "mock:video"



# --- lost updates (raweb): a poll never overwrites what the worker stored --------------------------------

def test_a_poll_racing_the_worker_never_overwrites_a_stored_take(person, s):
    from types import SimpleNamespace

    from genshothelpers import media as store_media
    from studio.takes import video
    from studio.takes.models import Take
    from videotakehelpers import poll_racing_the_worker
    keyframe(person, s.project_id, s.shot_id)
    q = quote(person, s.shot_id, seed=7).json()["quote"]
    job_id, _, _ = jobs_of_quote(person, q["id"])[0]
    with tenant_session(person.company_id) as db:
        tid = uuid.UUID(db.execute(text("select input->'target'->>'take_id' from jobs where id = :j"),
                                   {"j": job_id}).scalar())
        clip = store_media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), b"not-really-a-clip")

    def poll(db):
        t = db.get(Take, tid)
        video.sync_states(db, [t])
        return {"state": t.state}
    seen = poll_racing_the_worker(person, job_id,
                                  lambda w: video.on_stored(w, {"take_id": str(tid)}, SimpleNamespace(id=None), [clip]),
                                  poll)
    assert seen["state"] == "ready"  # the poll answers with the committed row, not its stale read
    with tenant_session(person.company_id) as db:
        t = db.get(Take, tid)
        assert (t.state, t.media_id) == ("ready", clip)
    clear_queue()


def test_a_take_left_running_is_healed_when_its_job_succeeded(person, s):
    from studio.db import owner_engine
    keyframe(person, s.project_id, s.shot_id)
    q = quote(person, s.shot_id, seed=8).json()["quote"]
    run_quote_jobs(person, q["id"])
    a = next(t for t in person.client.get(f"/api/shots/{s.shot_id}/takes").json()["takes"] if t["slot"] == "A")
    assert a["state"] == "ready"
    with owner_engine().begin() as c:  # what the lost update left behind, with the clip link lost too
        c.execute(text("update takes set state = 'running', media_id = null, duration_s = null where id = :i"),
                  {"i": a["id"]})
        c.execute(text("update take_pairs set state = 'running' where id = :p"), {"p": a["pair_id"]})
    st = person.client.get(f"/api/shots/{s.shot_id}/takes").json()
    healed = next(t for t in st["takes"] if t["id"] == a["id"])
    assert healed["state"] == "ready" and healed["media_id"] == a["media_id"] and healed["duration_s"]
    assert next(p for p in st["pairs"] if p["id"] == a["pair_id"])["state"] == "ready"


# --- the worker registers takes as review subjects ------------------------------------------------------

def test_the_worker_alone_registers_takes_as_review_subjects():
    """A fresh process that loads only the job registry (what `studio.jobs.worker` does) knows kind `take`."""
    import subprocess
    import sys
    code = ("from studio.jobs import registry; registry.load_handlers(); "
            "from studio.review import subjects; print(subjects.kind_of('take') is not None)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.stdout.strip().splitlines()[-1] == "True", out.stderr[-2000:]


def test_a_take_stored_by_the_worker_queues_its_review_check(person, s):
    from studio.review import subjects
    from studio.takes import video
    subjects._KINDS.pop("take", None)  # as in a worker process that never ran the app's init
    video.register()  # what importing studio.takes.video does in the worker
    r = person.client.put(f"/api/projects/{s.project_id}/review-settings", json={"autocheck_enabled": True})
    assert r.status_code == 200, r.text
    keyframe(person, s.project_id, s.shot_id)
    run_quote_jobs(person, quote(person, s.shot_id, seed=9).json()["quote"]["id"])
    takes = [t for t in person.client.get(f"/api/shots/{s.shot_id}/takes").json()["takes"] if t["slot"]]
    assert {t["state"] for t in takes} == {"ready"}
    with tenant_session(person.company_id) as db:
        rows = db.execute(text("select c.subject_id, j.kind from auto_checks c join jobs j on j.id = c.job_id "
                               "where c.subject_kind = 'take'")).all()
    assert {str(r[0]) for r in rows} == {t["id"] for t in takes}
    assert {r[1] for r in rows} == {"review.framegrid"}
    with tenant_session(person.company_id) as db:
        label = subjects.load(db, "take", uuid.UUID(takes[0]["id"])).label
    assert takes[0]["label"] == f"Take {takes[0]['n']}{takes[0]['slot']}"
    assert label == f"12B · {takes[0]['label']}"  # "12B · Take 1A", not "Take 12B 1A"
