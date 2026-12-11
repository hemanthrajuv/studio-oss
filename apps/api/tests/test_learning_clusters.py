# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 5.1: flags join their (reason, prompt) cluster when created; cluster list and detail."""
import uuid

import pytest
from sqlalchemy import text

from genshothelpers import scene_12b
from peoplehelpers import new_member, uid
from studio.db import owner_engine, tenant_session
from studio.generation.models import Keyframe
from videotakehelpers import keyframe

ACK = {"uncalibrated_ack": True}  # evals-and-arena: promoting on an uncalibrated judge needs the acknowledgement

STILL = "f1ac7bfd-d44e-4667-b192-e8ffcbc54e7a"  # keyframe.still v1 in library/library.sqlite


@pytest.fixture
def shot(person):
    return scene_12b(person)


def frame(person, sc, n, prompt_version_id=STILL):
    kid = keyframe(person, sc.project_id, sc.shot_id, n=n, seed=100 + n, choose=False)
    with tenant_session(person.company_id) as db:
        db.get(Keyframe, uuid.UUID(kid)).prompt_version_id = uuid.UUID(prompt_version_id) if prompt_version_id else None
    return kid


def reject(p, kid, reason="looks_at_lens", note="eyes to lens"):
    r = p.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "rejected", "reason": reason,
                                                                   "note": note})
    assert r.status_code == 201, r.text
    return r.json()


def clusters(p):
    r = p.client.get("/api/feedback/clusters")
    assert r.status_code == 200, r.text
    return r.json()


def test_same_cause_groups_and_no_prompt_cluster(person, shot):
    a, b, c = frame(person, shot, 1), frame(person, shot, 2), frame(person, shot, 3, prompt_version_id=None)
    reject(person, a)
    reject(person, b, note="looks into the lens at 0.2 s")
    reject(person, c)
    reject(person, frame(person, shot, 4), reason="wrong_scale")

    got = {(x["reason"], x["prompt_key"]): x for x in clusters(person)}
    lens = got[("looks_at_lens", "keyframe.still")]
    assert lens["count"] == 2 and lens["stage"] == "flagged" and lens["reason_label"] == "Looks at the lens"
    assert got[("looks_at_lens", None)]["count"] == 1
    assert got[("wrong_scale", "keyframe.still")]["count"] == 1
    with owner_engine().connect() as conn:
        ids = conn.execute(text("select distinct cluster_id from review_flags where subject_id in (:a, :b)"),
                           {"a": a, "b": b}).scalars().all()
    assert [str(i) for i in ids] == [str(lens["id"])]

    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert [f["note"] for f in d["flags"]] == ["looks into the lens at 0.2 s", "eyes to lens"]
    assert d["flags"][0]["by"]["name"] and d["flags"][0]["subject"]["kind"] == "keyframe"
    assert {e["id"] for e in d["examples"]} == {a, b} and all(e["media_url"] for e in d["examples"])
    assert d["suggestion"] is None


def test_week_share_and_example_cap(person, shot):
    kids = [frame(person, shot, n) for n in range(1, 9)]
    for k in kids:
        reject(person, k)
    other = frame(person, shot, 20)
    reject(person, other, reason="wrong_scale")
    # an old flag counts toward the total but not this week's share
    with owner_engine().begin() as c:
        c.execute(text("update review_flags set created_at = now() - interval '10 days' where subject_id = :k"),
                  {"k": kids[0]})
    lens = next(x for x in clusters(person) if x["reason"] == "looks_at_lens")
    assert lens["count"] == 8 and lens["this_week"] == 7
    assert lens["week_share"] == round(7 / 8, 4)  # 7 of this week's 8 rejections
    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert len(d["examples"]) == 6 and len(d["flags"]) == 8


def test_clusters_are_scoped_and_isolated(person, other, shot):
    reject(person, frame(person, shot, 1))
    lens = clusters(person)[0]
    assert other.client.get(f"/api/feedback/clusters/{lens['id']}").status_code == 404
    assert clusters(other) == []
    client = new_member(person, "client", "Cleo")
    assert person.client.post(f"/api/projects/{shot.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert client.client.get("/api/feedback/clusters").status_code == 403


def test_assign_is_idempotent(person, shot):
    from studio.learning import clusters as cl
    reject(person, frame(person, shot, 1))
    with tenant_session(person.company_id) as db:
        fid, cid = db.execute(text("select id, cluster_id from review_flags")).one()
        assert cl.assign(db, person.company_id, fid) == cid


# ---- 5.2: suggestion, candidate, stages ----------------------------------------------------------------

KEYFRAME_BASICS_V1 = "e85f2d75-d38c-472a-92c0-5e5ec94ca5dd"  # live library rubric version


def _suggest(person, cluster_id, data):
    from jobhelpers import claim_until, clear_queue
    from studio.jobs.worker import Worker
    from studio.learning import packs_loader
    from studio.llm.fake import FAKE
    # the craft index is instance-wide: load it here, not by relying on the app having loaded it after the test
    # schema was built (a test that imports the app first leaves it loaded into the schema the rebuild drops)
    packs_loader.load(enqueue_sync=False)
    clear_queue()
    FAKE.reset()
    FAKE.reply("patterns.suggest", data=data)
    r = person.client.post(f"/api/feedback/clusters/{cluster_id}/suggest")
    assert r.status_code == 202, r.text
    Worker(["llm"]).run(claim_until("llm", uuid.UUID(r.json()["job_id"])))
    prompt = FAKE.calls[-1]
    FAKE.reset()
    return prompt


def test_suggest_cites_real_entries_and_candidate_goes_live(person, shot):
    reject(person, frame(person, shot, 1), note="she stares into the lens")
    lens = clusters(person)[0]
    proposed = ("{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}} off to one side of frame, never "
                "into the lens. {{setting}}. {{light}}.")
    call = _suggest(person, lens["id"], {"explanation": "The text names no gaze target strongly enough.",
                                         "proposed_text": proposed,
                                         "entry_ids": ["eyeline-and-the-lens", "made-up-entry"]})
    sent = str(call)
    assert "she stares into the lens" in sent and "eyeline-and-the-lens" in sent and "UNTRUSTED" in sent

    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert d["stage"] == "suggested"
    assert d["suggestion"]["proposed_text"] == proposed
    assert [e["entry_id"] for e in d["suggestion"]["entries"]] == ["eyeline-and-the-lens"]  # unknown id dropped

    r = person.client.post(f"/api/feedback/clusters/{lens['id']}/candidate", json={})
    assert r.status_code == 201, r.text
    cand = r.json()
    assert cand["source"] == "cluster" and cand["source_ref"] == str(lens["id"]) and cand["status"] == "candidate"
    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert d["stage"] == "candidate" and str(d["candidate_version_id"]) == cand["version_id"]
    lib_versions = person.client.get("/api/prompts/keyframe.still").json()["versions"]
    v = next(x for x in lib_versions if x["id"] == cand["version_id"])
    assert v["source"] == "cluster" and v["source_ref"] == str(lens["id"])

    # an eval run on the live rubric that the candidate won → evaluated, then promotion → live
    with owner_engine().begin() as c:
        c.execute(text(
            "insert into eval_runs (company_id, prompt_key, candidate_version_id, live_version_id, "
            "rubric_version_id, eval_set_ref, status, candidate_mean, live_mean, candidate_passed, live_passed, "
            "cases, won, finished_at) values (:c, 'keyframe.still', :cand, :live, :r, 'gaze', 'done', 0.9, 0.7, "
            "9, 7, 10, true, now())"),
            {"c": person.company_id, "cand": cand["version_id"], "live": STILL, "r": KEYFRAME_BASICS_V1})
    assert person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["stage"] == "evaluated"
    r = person.client.post(f"/api/prompts/keyframe.still/versions/{cand['version_id']}/promote", json=ACK)
    assert r.status_code == 200, r.text
    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert d["stage"] == "live" and d["live_at"] and d["flags_since_live"] == 0

    # a flag after the fix went live counts apart
    reject(person, frame(person, shot, 2, prompt_version_id=cand["version_id"]), note="still at the lens")
    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert d["count"] == 2 and d["flags_since_live"] == 1
    assert [f["after_live"] for f in d["flags"]] == [True, False]


def test_no_prompt_cluster_refuses_suggest_and_editors_only(person, shot):
    reject(person, frame(person, shot, 1, prompt_version_id=None))
    c = clusters(person)[0]
    r = person.client.post(f"/api/feedback/clusters/{c['id']}/suggest")
    assert r.status_code == 409 and r.json()["error"] == "no_prompt"
    reject(person, frame(person, shot, 2))
    lens = next(x for x in clusters(person) if x["prompt_key"])
    r = person.client.post(f"/api/feedback/clusters/{lens['id']}/candidate", json={})
    assert r.status_code == 409 and r.json()["error"] == "no_suggestion"
    artist = new_member(person, "artist", "Ari")
    assert artist.client.get(f"/api/feedback/clusters/{lens['id']}").status_code == 200
    assert artist.client.post(f"/api/feedback/clusters/{lens['id']}/suggest").status_code == 403


# ---- cross-project: notes reach only people who may see their project ------------------------------------

def _text(prompt) -> str:
    parts = prompt if isinstance(prompt, list) else [prompt]
    return "\n".join(p if isinstance(p, str) else p.text for p in parts)


def _two_projects(person, shot):
    """A lens cluster with a noted flag on project A (shot) and on project B; a producer who is only a client
    on A (so sees B's flags, never A's)."""
    b = scene_12b(person)
    reject(person, frame(person, shot, 1), note="secret note from A")
    reject(person, frame(person, b, 1), note="visible note from B")
    lens = next(c for c in clusters(person) if c["prompt_key"] == "keyframe.still")
    prod = new_member(person, "producer", "Pat Producer")
    assert person.client.post(f"/api/projects/{shot.project_id}/members",
                              json={"user_id": uid(prod), "role": "client"}).status_code == 201
    return lens, prod


def test_cluster_detail_shows_only_notes_the_reader_may_see(person, shot):
    lens, prod = _two_projects(person, shot)
    d = prod.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert [f["note"] for f in d["flags"]] == ["visible note from B"]
    assert "secret note from A" not in str(d)
    assert len(person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["flags"]) == 2


def test_suggestion_draws_only_on_the_askers_projects(person, shot):
    lens, prod = _two_projects(person, shot)
    call = _suggest(prod, lens["id"], {"explanation": "Name the gaze target.", "proposed_text": "{{subject}} looks off",
                                       "entry_ids": []})
    sent = _text(call.prompt)
    assert "visible note from B" in sent and "secret note from A" not in sent
    s = prod.client.get(f"/api/feedback/clusters/{lens['id']}").json()["suggestion"]
    assert s["hidden"] is False and s["explanation"] == "Name the gaze target."


def test_suggestion_from_unseen_notes_is_hidden_and_not_reusable(person, shot):
    lens, prod = _two_projects(person, shot)
    call = _suggest(person, lens["id"], {"explanation": "Quote: secret note from A", "proposed_text": "x {{subject}}",
                                         "entry_ids": []})
    assert "secret note from A" in _text(call.prompt)  # the owner sees both projects
    s = prod.client.get(f"/api/feedback/clusters/{lens['id']}").json()["suggestion"]
    assert s["hidden"] is True and "explanation" not in s and "proposed_text" not in s
    assert person.client.get(f"/api/feedback/clusters/{lens['id']}").json()["suggestion"]["hidden"] is False
    r = prod.client.post(f"/api/feedback/clusters/{lens['id']}/candidate", json={})
    assert r.status_code == 403 and r.json()["error"] == "suggestion_hidden"
    r = prod.client.post(f"/api/feedback/clusters/{lens['id']}/candidate", json={"text": "{{subject}} looks left"})
    assert r.status_code == 201, r.text
    with owner_engine().connect() as c:
        why = c.execute(text("select why from company_prompt_versions where id = :v"), {"v": r.json()["version_id"]}).scalar()
    assert "secret" not in (why or "")


# ---- evals-and-arena 6.3: "both bad" arena votes count in clusters ----------------------------------------

def _both_bad(person, project_id, reason="looks_at_lens", key="keyframe.still", note="both stare at the lens"):
    """One arena battle on `project_id` whose two outputs used `key`, voted both bad by `person`."""
    with owner_engine().begin() as c:
        pool = c.execute(text("insert into arena_pools (company_id, project_id, subject_kind, subject_ref, title, "
                              "source, source_ref) values (:c, :p, 'prompt', :k, 'Pool', 'take_pair', 'x') "
                              "returning id"), {"c": person.company_id, "p": project_id, "k": key}).scalar_one()
        a, b = (c.execute(text("insert into arena_contenders (company_id, pool_id, ref_kind, ref_id, display_name) "
                               "values (:c, :p, 'model', :r, :r) returning id"),
                          {"c": person.company_id, "p": pool, "r": r}).scalar_one() for r in ("m1", "m2"))
        out = f'{{"prompt_key": "{key}"}}'
        battle = c.execute(text("insert into arena_battles (company_id, pool_id, a_contender_id, b_contender_id, "
                                "a_output, b_output) values (:c, :p, :a, :b, cast(:o as jsonb), cast(:o as jsonb)) "
                                "returning id"), {"c": person.company_id, "p": pool, "a": a, "b": b, "o": out}
                           ).scalar_one()
        c.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice, reason_code, "
                       "note) values (:c, :b, :v, 'a', 'both_bad', :r, :n)"),
                  {"c": person.company_id, "b": battle, "v": uid(person), "r": reason, "n": note})
        # evals-and-arena makes the cluster row on the vote; done here by hand
        c.execute(text("insert into rejection_clusters (company_id, reason_code, prompt_key) values (:c, :r, :k) "
                       "on conflict (company_id, reason_code, prompt_key) do nothing"),
                  {"c": person.company_id, "r": reason, "k": key})
    return str(pool), str(battle)


def test_arena_both_bad_votes_count_and_link_the_battle(person, shot):
    reject(person, frame(person, shot, 1))
    pool, battle = _both_bad(person, shot.project_id)
    lens = next(c for c in clusters(person) if c["prompt_key"] == "keyframe.still" and c["reason"] == "looks_at_lens")
    assert lens["count"] == 2 and lens["this_week"] == 2 and lens["arena_votes"] == 1
    d = person.client.get(f"/api/feedback/clusters/{lens['id']}").json()
    assert len(d["flags"]) == 1  # no review flag is made for a vote
    arena = [e for e in d["examples"] if e["kind"] == "arena_battle"]
    assert arena == [{"kind": "arena_battle", "battle_id": battle, "pool_id": pool, "created_at": arena[0]["created_at"]}]
    assert "both stare at the lens" not in str(d) and person.name not in str(arena)


def test_arena_only_cluster_lists_and_hidden_projects_do_not_count(person, shot):
    b = scene_12b(person)
    _both_bad(person, shot.project_id, reason="wrong_scale")
    _both_bad(person, b.project_id, reason="wrong_scale")
    scale = next(c for c in clusters(person) if c["reason"] == "wrong_scale")
    assert scale["count"] == 2 and scale["arena_votes"] == 2 and scale["stage"] == "flagged"
    prod = new_member(person, "producer", "Pat Producer")
    assert person.client.post(f"/api/projects/{shot.project_id}/members",
                              json={"user_id": uid(prod), "role": "client"}).status_code == 201
    mine = next(c for c in clusters(prod) if c["reason"] == "wrong_scale")
    assert mine["count"] == 1  # only project B's vote
    d = prod.client.get(f"/api/feedback/clusters/{scale['id']}").json()
    assert len([e for e in d["examples"] if e["kind"] == "arena_battle"]) == 1
