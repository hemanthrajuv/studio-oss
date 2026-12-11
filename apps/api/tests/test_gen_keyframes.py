# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.2-8.4: keyframes with the mock provider: drafts, Gate D, finals from a chosen draft, re-roll, choose,
lineage, needs a look, and lock test images."""
import uuid

import pytest
from sqlalchemy import select, text

from genquotehelpers import jobs_of_quote
from genshothelpers import NELL_DESCRIPTOR, lock, media, pass_gate_d, picture, scene_12b, set_models
from jobhelpers import claim_until, clear_queue
from studio.db import owner_engine, tenant_session
from studio.generation import events, presets
from studio.generation.providers import registry
from studio.jobs.worker import Worker


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    registry.reset()


def run_jobs(person, qid):
    for job_id, _state, _ in jobs_of_quote(person, qid):
        Worker(["gen"]).run(claim_until("gen", job_id))


def drafts(person, s, n=4, **body):
    r = person.client.post(f"/api/shots/{s.shot_id}/keyframes/quote", json={"count": n, **body})
    assert r.status_code == 201, r.text
    return r.json()


def kfs(person, s):
    r = person.client.get(f"/api/shots/{s.shot_id}/keyframes")
    assert r.status_code == 200, r.text
    return r.json()


def test_four_drafts_with_their_own_seeds_and_full_lineage(person, s):
    fired = []
    hook = events.on_output_completed(lambda kind, i: fired.append((kind, str(i))))
    try:
        body = drafts(person, s)
        assert body["started"] and body["quote"]["total_usd"] == 0 and body["quote"]["run_count"] == 4
        run_jobs(person, body["quote"]["id"])
    finally:
        events.off_output_completed(hook)
    ks = kfs(person, s)
    assert [k["n"] for k in ks] == [1, 2, 3, 4] and {k["tier"] for k in ks} == {"draft"}
    assert all(k["state"] == "ready" and k["media_id"] for k in ks)
    assert len({k["seed"] for k in ks}) == 4
    assert sorted(i for _, i in fired) == sorted(k["id"] for k in ks) and {k for k, _ in fired} == {"keyframe"}

    lin = person.client.get(f"/api/keyframes/{ks[0]['id']}").json()
    assert NELL_DESCRIPTOR in lin["prompt_sent"]
    lock_part = next(p for p in lin["prompt_parts"] if p["source_kind"] == "lock")
    assert lock_part["text"] == NELL_DESCRIPTOR and lock_part["source_ref"]["version"] == 2
    assert lin["lock_versions"][s.lock_id]["version"] == 2
    assert lin["prompt_typed"] == "Nell lifts the safety lamp to the rain-streaked glass"
    assert [r["role"] for r in lin["references"]] == ["identity", "prop"]
    assert all(len(r["sha256"]) == 64 for r in lin["references"])
    chips = {c["group"]: c for c in lin["chips"]}
    assert set(chips) == {"size", "lens"} and chips["lens"]["pack"] == "camera-presets" and chips["lens"]["pack_version"]
    assert any(p["source_kind"] == "chip" and p["source_ref"]["pack_version"] for p in lin["prompt_parts"])
    assert lin["model_id"] == "mock:image" and lin["provider_id"] == "mock" and lin["quote_id"] and lin["run_id"]
    assert "prompt_version_id" in lin and lin["settings"]["width"]


def test_references_snapshot_survives_a_removed_reference(person, s):
    body = drafts(person, s, 1)
    run_jobs(person, body["quote"]["id"])
    [k] = kfs(person, s)
    refs = person.client.get(f"/api/shots/{s.shot_id}/references").json()["references"]
    lamp = next(r for r in refs if r["role"] == "prop")
    assert person.client.delete(f"/api/shot-references/{lamp['id']}").status_code == 204
    lin = person.client.get(f"/api/keyframes/{k['id']}").json()
    assert s.lamp_media in [r["media_id"] for r in lin["references"]]


def test_gate_d_refusal_names_what_is_missing(person):
    from studio.projects import registry as stage_registry
    set_models(person)
    sc = scene_12b(person)
    with stage_registry.isolated("references"):
        stage_registry.gate_requirement("references", lambda db, p: ["Tag board has no kept picture"])
        r = person.client.post(f"/api/shots/{sc.shot_id}/keyframes/quote", json={"count": 4})
    assert r.status_code == 409 and r.json()["error"] == "gate_closed"
    body = r.json()
    assert "Tag board" in body["detail"] and body["missing"] == ["Tag board has no kept picture"]
    assert body["link"].endswith("/references")
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from quotes where project_id = :p"), {"p": sc.project_id}).scalar() == 0


def test_final_needs_a_chosen_draft_then_records_it(person, s):
    set_models(person, final_params={"mock_price_usd": 0.5})
    r = person.client.post(f"/api/shots/{s.shot_id}/keyframes/final/quote", json={})
    assert r.status_code == 409 and r.json()["error"] == "choose_a_draft"
    assert "Choose a draft first" in r.json()["detail"]

    run_jobs(person, drafts(person, s)["quote"]["id"])
    d3 = kfs(person, s)[2]
    r = person.client.post(f"/api/keyframes/{d3['id']}/final/quote", json={})
    assert r.status_code == 409 and r.json()["error"] == "choose_a_draft"  # not chosen yet
    assert person.client.post(f"/api/shots/{s.shot_id}/keyframes/{d3['id']}/choose").status_code == 200

    r = person.client.post(f"/api/shots/{s.shot_id}/keyframes/final/quote", json={})
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    assert not r.json()["started"] and q["state"] == "open" and q["total_usd"] == 0.5 and q["needs_yes"]
    assert jobs_of_quote(person, q["id"]) == []  # paid: nothing runs before the yes
    assert person.client.post(f"/api/quotes/{q['id']}/accept", json={}).status_code == 200
    run_jobs(person, q["id"])

    final = next(k for k in kfs(person, s) if k["tier"] == "final")
    assert final["parent_id"] == d3["id"] and final["state"] == "ready" and final["seed"] == d3["seed"]
    fl = person.client.get(f"/api/keyframes/{final['id']}").json()
    dl = person.client.get(f"/api/keyframes/{d3['id']}").json()
    assert fl["prompt_sent"] == dl["prompt_sent"] and fl["references"] == dl["references"]
    assert fl["chips"] == dl["chips"] and fl["relation"] == "final" and fl["settings"]["seed_from_draft"] is True
    assert [e["id"] for e in fl["earlier"]] == [d3["id"]] and [x["id"] for x in dl["later"]] == [final["id"]]

    # choose the final: the shot's storyboard slot now shows it
    assert person.client.post(f"/api/shots/{s.shot_id}/keyframes/{final['id']}/choose").status_code == 200
    assert person.client.get(f"/api/shots/{s.shot_id}").json()["chosen_keyframe_id"] == final["id"]
    assert [k["chosen"] for k in kfs(person, s)].count(True) == 1


def test_reroll_keeps_inputs_with_a_new_seed(person, s):
    run_jobs(person, drafts(person, s, 1)["quote"]["id"])
    [d1] = kfs(person, s)
    r = person.client.post(f"/api/keyframes/{d1['id']}/reroll/quote", json={})
    assert r.status_code == 201 and r.json()["started"]
    run_jobs(person, r.json()["quote"]["id"])
    rr = next(k for k in kfs(person, s) if k["relation"] == "reroll")
    assert rr["parent_id"] == d1["id"] and rr["seed"] != d1["seed"] and rr["tier"] == "draft"
    a = person.client.get(f"/api/keyframes/{rr['id']}").json()
    b = person.client.get(f"/api/keyframes/{d1['id']}").json()
    assert a["prompt_sent"] == b["prompt_sent"] and a["references"] == b["references"]
    assert [x["id"] for x in b["later"]] == [rr["id"]]


def test_choose_rules(person, other, s):
    from peoplehelpers import new_member
    run_jobs(person, drafts(person, s, 1)["quote"]["id"])
    [k] = kfs(person, s)
    reviewer = new_member(person, "reviewer", "Rae")
    assert reviewer.client.post(f"/api/shots/{s.shot_id}/keyframes/{k['id']}/choose").status_code == 403
    assert other.client.post(f"/api/shots/{s.shot_id}/keyframes/{k['id']}/choose").status_code == 404
    assert other.client.get(f"/api/keyframes/{k['id']}").status_code == 404
    assert other.client.post(f"/api/shots/{s.shot_id}/keyframes/quote", json={"count": 1}).status_code == 404


def test_lock_superseded_marks_needs_a_look_without_changing(person, s):
    run_jobs(person, drafts(person, s, 2)["quote"]["id"])
    before = [person.client.get(f"/api/keyframes/{k['id']}").json() for k in kfs(person, s)]
    with tenant_session(person.company_id) as db:
        from studio.preproduction.models import CharacterLock
        db.execute(text("update character_locks set state = 'superseded' where id = :i"), {"i": s.lock_id})
        plate = media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), picture(77))
        lock(db, uuid.UUID(person.company_id), uuid.UUID(s.nell_id), plate, 3, NELL_DESCRIPTOR + ", older")
        assert db.scalar(select(CharacterLock.n).where(CharacterLock.state == "held",
                                                       CharacterLock.asset_id == uuid.UUID(s.nell_id))) == 3
    ks = kfs(person, s)
    assert all(k["needs_look"] for k in ks)
    reason = ks[0]["needs_look_reasons"][0]
    assert reason["kind"] == "lock" and reason["from_version"] == 2 and reason["to_version"] == 3
    assert "Nell's lock is now v3" in reason["message"]
    kfs(person, s)  # reading again adds nothing twice
    after = [person.client.get(f"/api/keyframes/{k['id']}").json() for k in ks]
    assert len(after[0]["needs_look_reasons"]) == 1
    for b, a in zip(before, after, strict=True):
        assert (a["prompt_sent"], a["media_id"], a["references"], a["seed"]) == \
               (b["prompt_sent"], b["media_id"], b["references"], b["seed"])


def test_pack_version_change_marks_needs_a_look(person, s):
    run_jobs(person, drafts(person, s, 1)["quote"]["id"])
    try:
        with owner_engine().begin() as c:
            c.execute(text("update preset_entries set pack_version = pack_version || '.1' where pack_id = 'camera-presets'"))
        [k] = kfs(person, s)
        assert k["needs_look"] and k["needs_look_reasons"][0]["kind"] == "pack"
        assert "camera-presets" in k["needs_look_reasons"][0]["message"]
    finally:
        presets.sync()


def test_lock_test_images_generated_through_a_quote(person, s):
    from studio.preproduction.models import LockTest
    with tenant_session(person.company_id) as db:
        plate = media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), picture(88))
        lk = lock(db, uuid.UUID(person.company_id), uuid.UUID(s.nell_id), plate, 3, NELL_DESCRIPTOR, state="testing")
        for i, purpose in enumerate(["Front close-up", "Three-quarter medium", "Profile", "Full figure in motion",
                                     "Wide with a small face"], start=1):
            db.add(LockTest(company_id=uuid.UUID(person.company_id), lock_id=lk.id, idx=i, purpose=purpose,
                            hint="soft even light"))
        lock_id = str(lk.id)
    r = person.client.post(f"/api/locks/{lock_id}/tests/generate/quote", json={})
    assert r.status_code == 201, r.text
    assert r.json()["started"] and r.json()["quote"]["run_count"] == 5
    run_jobs(person, r.json()["quote"]["id"])
    with tenant_session(person.company_id) as db:
        tests = db.scalars(select(LockTest).where(LockTest.lock_id == uuid.UUID(lock_id)).order_by(LockTest.idx)).all()
        assert all(t.media_id and t.origin == "generated" and t.verdict == "pending" for t in tests)
        kf = db.execute(text("select prompt_sent, lock_test_id from keyframes where lock_test_id is not null")).all()
    assert len(kf) == 5 and all(NELL_DESCRIPTOR in p for p, _ in kf)
    assert any("Profile" in p for p, _ in kf)


def test_prompt_preview_before_quoting(person, s):
    r = person.client.get(f"/api/shots/{s.shot_id}/keyframes/prompt")
    assert r.status_code == 200, r.text
    p = r.json()
    assert NELL_DESCRIPTOR in p["prompt_sent"] and p["gate_closed"] is None and p["model_id"] == "mock:image"
    assert {x["source_kind"] for x in p["parts"]} >= {"shot_plan", "lock", "chip"}
    typed = person.client.get(f"/api/shots/{s.shot_id}/keyframes/prompt",
                              params={"prompt": "Nell does not look at the camera", "chips": ""}).json()
    assert typed["chips"] == [] and any(w["code"] == "negation" for w in typed["lint"])
    # the preview matches what the quote then records
    run_jobs(person, drafts(person, s, 1)["quote"]["id"])
    [k] = kfs(person, s)
    assert person.client.get(f"/api/keyframes/{k['id']}").json()["prompt_sent"] == p["prompt_sent"]
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from quotes where project_id = :p"), {"p": s.project_id}).scalar() == 1


def test_a_poll_racing_the_worker_never_overwrites_ready(person, s):
    """raweb's lost update: the API read the job as running while the worker had written `ready` but not
    committed; the API's UPDATE waited on the row lock, then wrote `running` over `ready` for good."""
    import threading
    import time
    from types import SimpleNamespace

    from studio.db import app_session, set_company
    from studio.generation import keyframes as kf
    from studio.generation.models import Keyframe

    q = drafts(person, s, 1)["quote"]
    [(job_id, _, _)] = jobs_of_quote(person, q["id"])
    claimed = claim_until("gen", job_id)  # the job is now `running`; its keyframe is still `queued`
    with tenant_session(person.company_id) as db:
        [kid] = db.execute(text("select id from keyframes where quote_id = :q"), {"q": q["id"]}).scalars().all()
        pic = media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), picture(91))

    # the worker stores the picture and holds the row lock, not yet committed
    worker = app_session()
    wtx = worker.begin()
    set_company(worker, person.company_id)
    kf.on_stored(worker, {"keyframe_id": str(kid)}, SimpleNamespace(id=None), [pic])

    # the API polls: it reads the job as running, then its write waits on the worker's lock
    done, seen = threading.Event(), {}

    def poll():
        with tenant_session(person.company_id) as db:
            k = db.get(Keyframe, kid)
            kf.sync_states(db, [k])
            seen["state"] = k.state
        done.set()

    t = threading.Thread(target=poll)
    t.start()
    time.sleep(0.8)
    assert not done.is_set(), "the poll should be waiting on the worker's row lock"
    wtx.commit()
    worker.close()
    t.join(10)
    assert done.is_set()
    with tenant_session(person.company_id) as db:
        k = db.get(Keyframe, kid)
        assert (k.state, k.media_id) == ("ready", pic)
    assert seen["state"] == "ready"  # the poll's own answer is the committed row, not its stale read
    clear_queue()
    del claimed


def test_a_keyframe_left_running_is_healed_when_its_job_succeeded(person, s):
    run_jobs(person, drafts(person, s, 1)["quote"]["id"])
    [k] = kfs(person, s)
    with owner_engine().begin() as c:  # what the lost update left behind
        c.execute(text("update keyframes set state = 'running' where id = :i"), {"i": k["id"]})
    [healed] = kfs(person, s)
    assert healed["state"] == "ready" and healed["media_id"] == k["media_id"]
    with owner_engine().begin() as c:  # even with the picture link lost too, the run's output restores it
        c.execute(text("update keyframes set state = 'running', media_id = null where id = :i"), {"i": k["id"]})
    [healed] = kfs(person, s)
    assert healed["state"] == "ready" and healed["media_id"] == k["media_id"]


GUEST_KEYFRAME_FIELDS = {"id", "project_id", "shot_id", "n", "tier", "relation", "parent_id", "state", "media_id",
                         "chosen", "created_at"}


def test_a_guest_sees_only_the_picture_not_the_lineage(person, s):
    """ll2's security pass: a client with the shot shared to them gets the frames, never the prompt, model,
    seed, settings, references or lock versions (the allowlist below is all a guest may read)."""
    from peoplehelpers import new_member, uid
    run_jobs(person, drafts(person, s, 2)["quote"]["id"])
    full = kfs(person, s)
    client = new_member(person, "client", "Cleo")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert client.client.get(f"/api/shots/{s.shot_id}/keyframes").status_code == 404  # not shared yet
    r = person.client.post(f"/api/projects/{s.project_id}/shares",
                           json={"user_id": uid(client), "items": [{"item_type": "shot", "item_id": s.shot_id}]})
    assert r.status_code in (200, 201), r.text

    rows = client.client.get(f"/api/shots/{s.shot_id}/keyframes").json()
    assert [x["id"] for x in rows] == [x["id"] for x in full] and all(x["media_id"] for x in rows)
    empty = (None, "", [], {}, False)
    for row in rows:
        assert {k for k, v in row.items() if v not in empty} <= GUEST_KEYFRAME_FIELDS, row

    lin = client.client.get(f"/api/keyframes/{full[0]['id']}").json()
    for nested in lin["earlier"] + lin["later"]:
        assert {k for k, v in nested.items() if v not in empty} <= GUEST_KEYFRAME_FIELDS
    lin_visible = {k for k, v in lin.items() if v not in empty and k not in ("earlier", "later")}
    assert lin_visible <= GUEST_KEYFRAME_FIELDS, lin_visible - GUEST_KEYFRAME_FIELDS
    assert NELL_DESCRIPTOR not in str(lin) and "mock:image" not in str(lin) and str(full[0]["seed"]) not in str(lin)

    assert client.client.get(f"/api/shots/{s.shot_id}/keyframes/prompt").status_code == 403
    assert client.client.get(f"/api/shots/{s.shot_id}/references").status_code == 403
    # the team still sees everything
    team = person.client.get(f"/api/keyframes/{full[0]['id']}").json()
    assert team["prompt_sent"] and team["references"] and team["model_id"] == "mock:image" and team["seed"]
