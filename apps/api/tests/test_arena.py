# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 5.1-5.4: pools from an eval run, blind copies, battle serving, votes, reveals, ratings and
the project scope of every arena route. Outputs are seeded files; no model is called."""
import io
import json
import random
import subprocess

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy import text

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member, uid
from studio.arena import blind, rating, service
from studio.db import owner_engine
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE

PROMPT = "keyframe.still"
SECRET = "model=flux-secret-7 prompt v9"


def png(color, secret=SECRET) -> bytes:
    info = PngInfo()
    info.add_text("parameters", secret)
    out = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(out, "PNG", pnginfo=info)
    return out.getvalue()


def upload(person, project_id, data, name="out.png", ctype="image/png") -> str:
    r = person.client.post(f"/api/projects/{project_id}/assets", files={"file": (name, data, ctype)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def env(person):
    clear_queue()
    FAKE.reset()
    sc = scene_12b(person)
    yield sc
    FAKE.reset()


def versions(person):
    r = person.client.post(f"/api/prompts/{PROMPT}/versions",
                           json={"text": "{{style}}. {{subject}} {{action}}, never into the lens.", "why": "Gaze."})
    assert r.status_code == 201, r.text
    live = next(v for v in person.client.get(f"/api/prompts/{PROMPT}").json()["versions"] if v["status"] == "live")
    return r.json()["id"], live["id"]


def seed_run(person, project_id, cases=10, status="done"):
    from studio import library
    cand, live = versions(person)
    a = upload(person, project_id, png("red"), "flux-secret-7.png")
    b = upload(person, project_id, png("blue"), "v9-live.png")
    with owner_engine().begin() as c:
        rid = c.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, candidate_version_id, live_version_id, "
            "rubric_version_id, eval_set_ref, status, cases, won) values (:c, :p, :k, :cv, :lv, :rv, "
            "'library:stills', :st, :n, true) returning id"),
            {"c": person.company_id, "p": project_id, "k": PROMPT, "cv": cand, "lv": live, "n": cases, "st": status,
             "rv": library.current().live_rubric_version("keyframe-basics").id}).scalar_one()
        for i in range(cases):
            for variant, media in (("candidate", a), ("live", b)):
                c.execute(text("insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, "
                               "passed) values (:c, :r, :k, :v, cast(:o as jsonb), 0.8, true)"),
                          {"c": person.company_id, "r": rid, "k": f"case-{i}", "v": variant,
                           "o": json.dumps({"media_id": media})})
    return str(rid), cand, live


def run_jobs(pool):
    with owner_engine().connect() as c:
        ids = c.execute(text("select id from jobs where pool = :p and state = 'queued' order by created_at"),
                        {"p": pool}).scalars().all()
    for j in ids:
        Worker([pool]).run(claim_until(pool, j))


def make_pool(person, env, cases=10):
    rid, cand, live = seed_run(person, env.project_id, cases)
    r = person.client.post("/api/arena/pools", json={"source": "eval_run", "source_ref": rid})
    assert r.status_code == 201, r.text
    run_jobs("render")
    return r.json()["id"], cand, live


# --- 5.1 pools and blind copies -------------------------------------------------------------------------------

def test_a_pool_from_a_ten_case_run_has_ten_blind_battles(person, env):
    pid, cand, live = make_pool(person, env)
    p = person.client.get(f"/api/arena/pools/{pid}").json()
    assert p["status"] == "open" and p["battles"] == 10 and p["prompt_key"] == PROMPT
    assert p["live_version_id"] == live and {r["ref_id"] for r in p["ratings"]} == {cand, live}
    assert [x["code"] for x in p["reasons"]][0] == "looks_at_lens"
    b = person.client.get("/api/arena/next", params={"pool": pid}).json()
    for side in ("left", "right"):
        r = person.client.get(b["media"][side])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert b"flux-secret" not in r.content and b"parameters" not in r.content
        assert Image.open(io.BytesIO(r.content)).info == {} or "parameters" not in Image.open(io.BytesIO(r.content)).info
        assert "flux" not in r.headers.get("content-disposition", "")


def test_the_blind_copy_of_an_mp4_drops_its_title_tag(tmp_path):
    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=32x32:rate=5:duration=1", "-metadata", "title=flux-secret-7 v9",
                    "-metadata", "comment=prompt v9", "-pix_fmt", "yuv420p", str(src)], check=True)
    data = src.read_bytes()
    assert b"flux-secret-7" in data
    clean = blind.strip(data, "video/mp4")
    assert b"flux-secret-7" not in clean and b"prompt v9" not in clean and len(clean) > 1000


def test_a_pool_on_a_running_run_waits_and_then_prepares(person, env):
    rid, _, _ = seed_run(person, env.project_id, cases=3, status="running")
    pid = person.client.post("/api/arena/pools", json={"source": "eval_run", "source_ref": rid}).json()["id"]
    run_jobs("render")
    assert person.client.get(f"/api/arena/pools/{pid}").json()["status"] == "preparing"
    with owner_engine().begin() as c:
        c.execute(text("update eval_runs set status = 'done' where id = :r"), {"r": rid})
    person.client.get(f"/api/arena/pools/{pid}")   # notices the run is over and queues the preparation
    run_jobs("render")
    p = person.client.get(f"/api/arena/pools/{pid}").json()
    assert p["status"] == "open" and p["battles"] == 3


# --- 5.2 serving and blindness --------------------------------------------------------------------------------

def test_pre_vote_responses_name_no_contender_and_reveal_needs_a_vote(person, env):
    pid, cand, live = make_pool(person, env)
    p = person.client.get(f"/api/arena/pools/{pid}").json()
    forbidden = [cand, live, "flux", "candidate", "(live)", "v9"] + [r["contender_id"] for r in p["ratings"]] + \
        [r["display_name"] for r in p["ratings"]]
    b = person.client.get("/api/arena/next", params={"pool": pid})
    pre = [b.text, json.dumps(dict(b.headers))]
    for side in ("left", "right"):
        m = person.client.get(b.json()["media"][side])
        pre.append(json.dumps(dict(m.headers)))
    for body in pre:
        for f in forbidden:
            assert f not in body, f
    assert b.json()["media_kind"] == "image"
    bid = b.json()["battle_id"]
    r = person.client.get(f"/api/arena/battles/{bid}")
    assert r.status_code == 403 and r.json()["error"] == "vote_first"
    v = person.client.post(f"/api/arena/battles/{bid}/vote", json={"choice": "left"})
    assert v.status_code == 201
    rv = v.json()
    assert {rv["left"]["display_name"], rv["right"]["display_name"]} == {r["display_name"] for r in p["ratings"]}
    assert rv["tally"] == {"left": 1, "right": 0, "both_bad": 0, "skip": 0}


def test_two_voters_can_see_opposite_sides_of_one_battle(person, env):
    pid, _, _ = make_pool(person, env)
    other = new_member(person, "artist", "Art Ist")
    with owner_engine().connect() as c:
        battles = c.execute(text("select id from arena_battles where pool_id = :p"), {"p": pid}).scalars().all()
    flips = [b for b in battles if service.shown_left(b, uid(person)) != service.shown_left(b, uid(other))]
    assert flips
    b = flips[0]
    mine = person.client.get(f"/api/arena/battles/{b}/media/left").content
    theirs = other.client.get(f"/api/arena/battles/{b}/media/left").content
    assert mine != theirs and mine == other.client.get(f"/api/arena/battles/{b}/media/right").content


def test_next_serves_fewest_votes_first(person, env):
    pid, _, _ = make_pool(person, env, cases=3)
    other = new_member(person, "director", "Dir Ector")
    first = person.client.get("/api/arena/next", params={"pool": pid}).json()["battle_id"]
    person.client.post(f"/api/arena/battles/{first}/vote", json={"choice": "skip"})
    seen = {other.client.get("/api/arena/next", params={"pool": pid}).json()["battle_id"] for _ in range(10)}
    assert first not in seen


# --- 5.3 votes ------------------------------------------------------------------------------------------------

def test_vote_rules(person, env):
    pid, _, _ = make_pool(person, env, cases=3)
    bid = person.client.get("/api/arena/next", params={"pool": pid}).json()["battle_id"]
    url = f"/api/arena/battles/{bid}/vote"
    r = person.client.post(url, json={"choice": "both_bad"})
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    r = person.client.post(url, json={"choice": "both_bad", "reason_code": "bad_vibes"})
    assert r.status_code == 422 and r.json()["error"] == "bad_reason"
    r = person.client.post(url, json={"choice": "both_bad", "reason_code": "looks_at_lens", "note": "both stare"})
    assert r.status_code == 201 and r.json()["tally"]["both_bad"] == 1
    again = person.client.post(url, json={"choice": "left"})
    assert again.status_code == 409 and again.json()["error"] == "already_voted"
    with owner_engine().connect() as c:
        assert c.execute(text("select choice from arena_votes where battle_id = :b"), {"b": bid}).scalar() == "both_bad"
        assert c.execute(text("select count(*) from rejection_clusters where company_id = :c and reason_code = "
                              "'looks_at_lens' and prompt_key = :k"), {"c": person.company_id, "k": PROMPT}).scalar() == 1
    run_jobs("llm")
    p = person.client.get(f"/api/arena/pools/{pid}").json()
    assert all(r["both_bad"] == 1 and r["wins"] == 0 for r in p["ratings"])


def test_tallies_notes_and_names_only_after_your_own_vote(person, env):
    pid, _, _ = make_pool(person, env, cases=1)
    rev = new_member(person, "reviewer", "Rae Viewer")
    bid = person.client.get("/api/arena/next", params={"pool": pid}).json()["battle_id"]
    person.client.post(f"/api/arena/battles/{bid}/vote", json={"choice": "left", "note": "sharper eyes"})
    assert rev.client.get(f"/api/arena/battles/{bid}").status_code == 403
    nxt = rev.client.get("/api/arena/next", params={"pool": pid})
    assert "sharper" not in nxt.text and "tally" not in nxt.text
    r = rev.client.post(f"/api/arena/battles/{bid}/vote", json={"choice": "skip"}).json()
    assert r["notes"] == ["sharper eyes"] and sum(r["tally"].values()) == 2
    assert {v["name"] for v in r["voters"]} >= {"Rae Viewer"}   # a team workspace shows who voted


# --- 5.4 ratings ----------------------------------------------------------------------------------------------

def synthetic(true, n, seed):
    rng = random.Random(seed)
    ids, votes = list(true), []
    for _ in range(n):
        x, y = rng.sample(ids, 2)
        votes.append((x, y) if rng.random() < rating.win_probability(true[x], true[y]) else (y, x))
    return votes


def test_bradley_terry_recovers_order_and_intervals_cover_the_truth():
    true = {"a": 1100.0, "b": 1000.0, "c": 900.0}
    cover = {("a", "b"): 0, ("a", "c"): 0, ("b", "c"): 0}
    for t in range(50):
        f = rating.fit(list(true), synthetic(true, 300, 1000 + t), seed=t)
        for k in cover:
            lo, hi = f.diff_ci[k]
            cover[k] += lo <= true[k[0]] - true[k[1]] <= hi
        if t == 0:
            assert f.rating["a"] > f.rating["b"] > f.rating["c"]
            assert abs(sum(f.rating.values()) / 3 - 1000) < 1e-6
    assert all(v >= 45 for v in cover.values()), cover


def test_forty_five_votes_from_one_voter_are_not_significant():
    votes = [("cand", "live")] * 40 + [("live", "cand")] * 5
    f = rating.fit(["cand", "live"], votes, seed=3)
    direct = [(w, l, "only-voter") for w, l in votes]
    s = rating.significance(f, "cand", "live", direct, min_votes=30, min_voters=min(3, 5))
    assert not s.significant and s.direct_votes == 45 and s.voters == 1
    assert s.shortfall == ["1 of 3 distinct voters"]
    s2 = rating.significance(f, "cand", "live", [(w, l, f"v{i % 3}") for i, (w, l) in enumerate(votes)],
                             min_votes=30, min_voters=3)
    assert s2.significant


def test_the_pool_rates_after_votes_and_shows_left_side_rate(person, env):
    pid, cand, live = make_pool(person, env, cases=4)
    lefts = 0
    for _ in range(4):   # the candidate ("a": variants sort candidate before live) wins every battle
        b = person.client.get("/api/arena/next", params={"pool": pid}).json()
        side = "left" if service.shown_left(b["battle_id"], uid(person)) == "a" else "right"
        lefts += side == "left"
        person.client.post(f"/api/arena/battles/{b['battle_id']}/vote", json={"choice": side})
    run_jobs("llm")
    p = person.client.get(f"/api/arena/pools/{pid}").json()
    assert p["decisive_votes"] == 4 and p["left_win_rate"] == lefts / 4
    assert p["ratings"][0]["ref_id"] == cand and p["ratings"][0]["wins"] == 4
    assert sum(r["wins"] for r in p["ratings"]) == 4 and all(r["ci_low"] <= r["rating"] <= r["ci_high"]
                                                             for r in p["ratings"])
    assert p["significance"] and not p["significance"][0]["significant"]



def test_a_vote_committed_while_the_rating_job_is_claimed_still_reaches_the_ratings(person, env):
    """The debounce must not drop a vote: the queued rating job may not be claimed between a vote's insert and its
    commit, or the job counts without that vote and nothing re-rates the pool (a stale leaderboard)."""
    from types import SimpleNamespace
    from studio.db import tenant_session
    from studio.jobs import queue
    pid, cand, live = make_pool(person, env, cases=4)
    first = person.client.get("/api/arena/next", params={"pool": pid}).json()
    person.client.post(f"/api/arena/battles/{first['battle_id']}/vote", json={"choice": "left"})  # queues a rating
    second = person.client.get("/api/arena/next", params={"pool": pid}).json()
    with owner_engine().connect() as c:
        project, company = c.execute(text("select project_id, company_id from arena_pools where id = :p"),
                                     {"p": pid}).one()
    auth = SimpleNamespace(user_id=uid(person), company_id=company)
    with tenant_session(company) as db:                        # the second vote, not yet committed
        service.vote(db, auth, second["battle_id"], {project}, choice="left")
        claimed = queue.claim("llm")                            # a worker polls meanwhile
        if claimed is not None:                                 # it rates now, without the uncommitted vote
            with tenant_session(company) as other:
                service.rate(other, pid)
            with owner_engine().begin() as c:
                c.execute(text("update jobs set state = 'succeeded', finished_at = now() where id = :j"),
                          {"j": claimed.id})
    run_jobs("llm")
    assert person.client.get(f"/api/arena/pools/{pid}").json()["decisive_votes"] == 2


# --- scope ----------------------------------------------------------------------------------------------------

def test_the_arena_is_scoped_to_projects_the_voter_can_see(person, env):
    pid, _, _ = make_pool(person, env, cases=2)
    bid = person.client.get("/api/arena/next", params={"pool": pid}).json()["battle_id"]
    artist = new_member(person, "artist", "Ann Artist")
    assert person.client.post(f"/api/projects/{env.project_id}/members",
                              json={"user_id": uid(artist), "role": "client"}).status_code == 201
    assert pid not in {p["id"] for p in artist.client.get("/api/arena/pools").json()}
    assert artist.client.get(f"/api/arena/pools/{pid}").status_code == 404
    assert artist.client.get("/api/arena/next", params={"pool": pid}).status_code == 404
    assert artist.client.get(f"/api/arena/battles/{bid}/media/left").status_code == 404
    assert artist.client.post(f"/api/arena/battles/{bid}/vote", json={"choice": "left"}).status_code == 404
    client = new_member(person, "client", "Cleo Client")
    assert client.client.get("/api/arena/pools").status_code == 403
    assert artist.client.post("/api/arena/pools", json={"source": "eval_run",
                                                        "source_ref": pid}).status_code == 403


def test_a_playlist_posing_as_an_mp4_is_not_followed(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    playlist = f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile://{secret}\n#EXT-X-ENDLIST\n".encode()
    with pytest.raises(blind.NotBlindable):
        blind.strip(playlist, "video/mp4")


def test_a_variant_run_with_one_model_twice_gives_two_blind_contenders(person, env):
    from studio import library
    a = upload(person, env.project_id, png("red"), "a.png")
    b = upload(person, env.project_id, png("blue"), "b.png")
    with owner_engine().begin() as c:
        rid = c.execute(text(
            "insert into eval_runs (company_id, project_id, prompt_key, mode, variants, rubric_version_id, "
            "eval_set_ref, status, cases) values (:c, :p, :k, 'variants', cast(:v as jsonb), :rv, 'library:stills', "
            "'done', 2) returning id"),
            {"c": person.company_id, "p": env.project_id, "k": PROMPT,
             "v": json.dumps([{"key": "A", "model": "mock:image"}, {"key": "B", "model": "mock:image"}]),
             "rv": library.current().live_rubric_version("keyframe-basics").id}).scalar_one()
        for i in range(2):
            for variant, media in (("A", a), ("B", b)):
                c.execute(text("insert into eval_results (company_id, run_id, case_id, variant, output_ref, score, "
                               "passed) values (:c, :r, :k, :v, cast(:o as jsonb), 0.8, true)"),
                          {"c": person.company_id, "r": rid, "k": f"case-{i}", "v": variant,
                           "o": json.dumps({"media_id": media})})
    r = person.client.post("/api/arena/pools", json={"source": "eval_run", "source_ref": str(rid)})
    assert r.status_code == 201, r.text
    run_jobs("render")
    p = person.client.get(f"/api/arena/pools/{r.json()['id']}").json()
    assert p["status"] == "open" and p["battles"] == 2
    assert sorted((x["ref_kind"], x["ref_id"], x["display_name"]) for x in p["ratings"]) == \
        [("variant", "A", "mock:image · A"), ("variant", "B", "mock:image · B")]
