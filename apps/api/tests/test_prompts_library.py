# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 4.3: the prompt library endpoints, one test per scenario in specs/prompt-library."""
import hashlib
import uuid

import pytest
from sqlalchemy import text

from libraryhelpers import CRITERIA, prompt_version, rubric_version
from peoplehelpers import new_member, uid
from studio import library
from studio.db import owner_engine, tenant_session
from studio.library import schema, tool
from studio.library.schema import jtext

ACK = {"uncalibrated_ack": True}  # evals-and-arena: promoting on an uncalibrated judge needs the acknowledgement

KEY = "cards.shot"


def _rows(extra_v7: bool = False):
    rows = schema.empty()
    rows["prompts"] = [
        {"key": KEY, "title": "Shot card", "scenario_key": "closeup", "model_families": jtext(["flux"]),
         "source_entry_id": None},
        {"key": "cards.wide", "title": "Wide card", "scenario_key": "establishing",
         "model_families": jtext(["kling"]), "source_entry_id": None}]
    rows["prompt_versions"] = [prompt_version(KEY, n, f"Line one.\nVersion {n} for {{{{subject}}}}.",
                                              status="live" if n == 6 else "retired",
                                              vid=str(uuid.UUID(int=n))) for n in range(1, 7)]
    rows["prompt_versions"].append(prompt_version("cards.wide", 1, "Wide {{subject}}.", vid=str(uuid.UUID(int=99))))
    if extra_v7:
        rows["prompt_versions"].append(prompt_version(KEY, 7, "Line one.\nSeven for {{subject}}.", status="candidate",
                                                      vid=str(uuid.UUID(int=7))))
    rows["rubrics"] = [{"key": "keyframe-basics", "title": "Keyframe basics", "applies_to": jtext(["keyframe"]),
                        "source_entry_id": None}]
    rows["rubric_versions"] = [rubric_version("keyframe-basics", 1, CRITERIA)]
    return rows


@pytest.fixture
def lib(tmp_path, monkeypatch):
    d = tmp_path / "library"
    tool.save(_rows(), d)
    monkeypatch.setenv("STUDIO_LIBRARY_PATH", str(tool.sqlite_path(d)))
    library.clear_cache()
    yield d
    library.clear_cache()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def detail(who, key=KEY):
    r = who.client.get(f"/api/prompts/{key}")
    assert r.status_code == 200, r.text
    return r.json()


def by_label(d):
    return {v["label"]: v for v in d["versions"]}


def new_version(who, body="Line one.\nSix point one for {{subject}} and {{place}}.", **kw):
    return who.client.post(f"/api/prompts/{KEY}/versions", json={"text": body, "why": "warmer", **kw})


def won_run(company_id, candidate, live, *, won=True, rubric=None):
    rubric = rubric or library.current().live_rubric_version("keyframe-basics").id
    with owner_engine().begin() as c:
        return c.execute(text(
            "insert into eval_runs (company_id, prompt_key, candidate_version_id, live_version_id, rubric_version_id, "
            "eval_set_ref, status, candidate_mean, live_mean, candidate_passed, live_passed, cases, won, finished_at) "
            "values (:c, :k, :cand, :live, :r, 'gaze-set', 'done', 0.81, 0.74, 9, 8, 10, :won, now()) returning id"),
            {"c": company_id, "k": KEY, "cand": candidate, "live": live, "r": rubric, "won": won}).scalar()


def test_filter_by_scenario(lib, person):
    r = person.client.get("/api/prompts?scenario=closeup")
    assert r.status_code == 200
    [row] = r.json()
    assert row["key"] == KEY and row["live"]["label"] == "6" and row["candidates"] == []
    assert row["uses"] == 0 and row["approval_rate"] is None
    assert [p["key"] for p in person.client.get("/api/prompts?model=kling").json()] == ["cards.wide"]


def test_new_version_is_a_candidate_and_live_is_unchanged(lib, person):
    r = new_version(person)
    assert r.status_code == 201, r.text
    v = r.json()
    assert (v["label"], v["status"], v["origin"], v["previous_label"]) == ("6.1", "candidate", "company", "6")
    assert v["variables"] == ["place", "subject"]
    assert "-Version 6 for {{subject}}." in v["diff"] and "+Six point one for {{subject}} and {{place}}." in v["diff"]
    d = detail(person)
    assert d["live"]["label"] == "6" and by_label(d)["6.1"]["status"] == "candidate"
    assert new_version(person, body="Another for {{subject}}.").json()["label"] == "6.2"
    assert new_version(person, body="Line one.\nVersion 6 for {{subject}}.").status_code == 422  # same text


def test_text_cannot_change(lib, person):
    vid = new_version(person).json()["id"]
    with tenant_session(person.company_id) as db:  # the app role may only change status
        with pytest.raises(Exception, match="permission denied"):
            db.execute(text("update company_prompt_versions set text = 'changed' where id = :i"), {"i": vid})
    with pytest.raises(Exception, match="immutable"):  # and the trigger stops even the owner
        with owner_engine().begin() as c:
            c.execute(text("update company_prompt_versions set text = 'changed' where id = :i"), {"i": vid})
    assert person.client.put(f"/api/prompts/{KEY}/versions/{vid}", json={"text": "x"}).status_code in (404, 405)


def test_promote_without_a_win_is_refused(lib, person):
    vid = new_version(person).json()["id"]
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 409 and r.json()["error"] == "eval_required"
    assert "No winning eval run" in r.json()["detail"]
    won_run(person.company_id, vid, str(uuid.UUID(int=6)), won=False)  # a lost run is not a win
    assert person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote").json()["error"] == "eval_required"
    assert detail(person)["live"]["label"] == "6"


def test_promote_after_a_win(lib, person):
    before = sha(tool.sqlite_path(lib))
    vid = new_version(person).json()["id"]
    run = won_run(person.company_id, vid, str(uuid.UUID(int=6)))
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote", json=ACK)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["live"]["label"] == "6.1" and by_label(d)["6"]["status"] == "retired"
    entry = d["history"][0]
    assert (entry["kind"], entry["from"], entry["to"], entry["by"]) == ("promote", "6", "6.1", person.name)
    assert entry["evidence"]["eval_run_id"] == str(run)
    assert sha(tool.sqlite_path(lib)) == before  # promotion leaves the file alone


def test_a_win_on_an_uncalibrated_judge_without_the_acknowledgement_is_refused(lib, person):
    vid = new_version(person).json()["id"]
    won_run(person.company_id, vid, str(uuid.UUID(int=6)))
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")  # no acknowledgement
    assert r.status_code == 409 and r.json()["error"] == "uncalibrated_judge", r.text
    assert person.client.get(f"/api/prompts/{KEY}").json()["live"]["label"] == "6"  # nothing changed


def test_win_on_an_old_rubric_version_is_refused(lib, person):
    vid = new_version(person).json()["id"]
    old = library.current().live_rubric_version("keyframe-basics").id
    won_run(person.company_id, vid, str(uuid.UUID(int=6)), rubric=old)
    with tenant_session(person.company_id) as db:  # the company makes its own rubric version live
        rv = db.execute(text("insert into company_rubric_versions (company_id, rubric_key, base_version_id, label, "
                             "criteria, pass_threshold) values (:c, 'keyframe-basics', :b, '1.1', '[]', 0.7) "
                             "returning id"), {"c": person.company_id, "b": old}).scalar()
        db.execute(text("insert into company_rubrics (company_id, rubric_key, live_version_id, live_origin) "
                        "values (:c, 'keyframe-basics', :v, 'company') on conflict (company_id, rubric_key) "
                        "do update set live_version_id = :v, live_origin = 'company'"),
                   {"c": person.company_id, "v": rv})
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 409 and r.json()["error"] == "eval_stale_rubric"
    assert "keyframe-basics v1" in r.json()["detail"]


def test_roll_back_a_bad_promotion(lib, person):
    vid = new_version(person).json()["id"]
    won_run(person.company_id, vid, str(uuid.UUID(int=6)))
    assert person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote", json=ACK).status_code == 200
    r = person.client.post(f"/api/prompts/{KEY}/rollback")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["live"]["label"] == "6" and by_label(d)["6.1"]["status"] == "retired"
    assert [(e["kind"], e["from"], e["to"]) for e in d["history"] if e["kind"] != "version"][:2] == \
        [("rollback", "6.1", "6"), ("promote", "6", "6.1")]


def test_nothing_to_roll_back(lib, person):
    r = person.client.post(f"/api/prompts/{KEY}/rollback")
    assert r.status_code == 409 and r.json()["error"] == "nothing_to_roll_back"


def _take_like_output(company_id, version_id, verdict):
    with owner_engine().begin() as c:
        def q(sql, **kw):
            return c.execute(text(sql), {"c": company_id, **kw}).scalar()
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        shot = q("insert into shots (company_id, project_id, code) values (:c, :p, '1A') returning id", p=project)
        kf = q("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id, prompt_version_id) "
               "values (:c, :p, :s, 'mock:image', 'mock', :v) returning id", p=project, s=shot, v=version_id)
        q("insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, reason_code) "
          "values (:c, :p, 'keyframe', :k, :v, :r) returning id", p=project, k=kf, v=verdict,
          r=None if verdict == "approved" else "looks_at_lens")
        return kf


def test_open_a_candidate_shows_diff_score_and_approval(lib, person):
    v6 = str(uuid.UUID(int=6))
    for verdict in ("approved", "approved", "rejected"):
        _take_like_output(person.company_id, v6, verdict)
    tool.save(_rows(extra_v7=True), lib)  # an upgrade ships v7
    library.clear_cache()
    v7 = str(uuid.UUID(int=7))
    won_run(person.company_id, v7, v6)
    vs = by_label(detail(person))
    assert vs["7"]["status"] == "candidate" and vs["7"]["previous_label"] == "6"
    assert "+Seven for {{subject}}." in vs["7"]["diff"]
    assert vs["7"]["stats"]["eval"]["score"] == 0.81 and vs["7"]["stats"]["eval"]["won"] is True
    assert vs["6"]["stats"]["uses"] == 3 and vs["6"]["stats"]["approval_rate"] == round(2 / 3, 4)
    assert vs["6"]["status"] == "live"
    # a library version can be promoted too once it has won
    r = person.client.post(f"/api/prompts/{KEY}/versions/{v7}/promote", json=ACK)
    assert r.status_code == 200 and r.json()["live"] == {"id": v7, "label": "7", "origin": "library"}


def test_permissions(lib, person):
    artist = new_member(person, "artist", "Artist")
    assert artist.client.get(f"/api/prompts/{KEY}").status_code == 200
    r = new_version(artist)
    assert r.status_code == 403 and r.json()["permission"] == "prompts.edit"
    producer = new_member(person, "producer", "Producer")
    vid = new_version(producer).json()["id"]
    r = producer.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 403 and r.json()["permission"] == "prompts.promote"
    assert producer.client.post(f"/api/prompts/{KEY}/rollback").status_code == 403
    assert person.client.get("/api/prompts/no.such").status_code == 404


def test_companies_do_not_see_each_others_versions(lib, person, other):
    new_version(person)
    assert "6.1" not in by_label(detail(other))


# ---- promotion hooks (evals-and-arena registers these) ---------------------------------------------------

def test_promote_checks_see_extras_and_add_evidence(lib, person, monkeypatch):
    from studio.learning import library_service as svc
    seen = []

    def check(db, run, extras):
        seen.append(extras)
        if not extras.get("uncalibrated_ack"):
            raise svc.Refused("judge_uncalibrated", "The judge is not calibrated; acknowledge to promote.")
        return {"judge": "uncalibrated, acknowledged"}
    monkeypatch.setattr(svc, "PROMOTE_CHECKS", [check])
    vid = new_version(person).json()["id"]
    won_run(person.company_id, vid, str(uuid.UUID(int=6)))
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")  # no body at all
    assert r.status_code == 409 and r.json()["error"] == "judge_uncalibrated"
    assert seen[-1] == {"uncalibrated_ack": False, "by": uuid.UUID(uid(person))}
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote", json={"uncalibrated_ack": True})
    assert r.status_code == 200, r.text
    assert seen[-1]["uncalibrated_ack"] is True
    ev = r.json()["history"][0]["evidence"]
    assert ev["judge"] == "uncalibrated, acknowledged" and "eval_run_id" in ev


def test_promote_evidence_used_only_without_a_winning_run(lib, person, monkeypatch):
    from studio.learning import library_service as svc
    asked = []

    def none_provider(db, key, candidate_id, live_id):
        asked.append(("none", key, candidate_id, live_id))
        return None

    def arena(db, key, candidate_id, live_id):
        asked.append(("arena", key))
        return {"arena": "won 14 of 20"}
    monkeypatch.setattr(svc, "PROMOTE_EVIDENCE", [none_provider])
    vid = new_version(person).json()["id"]
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 409 and r.json()["error"] == "eval_required"  # every provider said None
    assert asked[0][:3] == ("none", KEY, vid)

    def short(db, key, candidate_id, live_id):
        raise svc.Refused("arena_short", "The arena needs 6 more votes.")
    monkeypatch.setattr(svc, "PROMOTE_EVIDENCE", [short])
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 409 and r.json()["error"] == "arena_short"

    monkeypatch.setattr(svc, "PROMOTE_EVIDENCE", [none_provider, arena])
    r = person.client.post(f"/api/prompts/{KEY}/versions/{vid}/promote")
    assert r.status_code == 200, r.text
    assert r.json()["history"][0]["evidence"] == {"arena": "won 14 of 20"}

    asked.clear()  # with a winning run the providers are not asked
    vid2 = new_version(person, body="Line one.\nVersion seven for {{subject}} and {{place}}.").json()["id"]
    won_run(person.company_id, vid2, r.json()["live"]["id"])
    assert person.client.post(f"/api/prompts/{KEY}/versions/{vid2}/promote", json=ACK).status_code == 200
    assert asked == []
