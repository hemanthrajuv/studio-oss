# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 7.2, 7.3: built-in rubrics, the completion hook (checks on/off), the frame grid job on a
fixture clip, and the judge job (fake adapter): weighted score, pass rule, usable spans, failure and re-run.
Checks never write a verdict."""
import io
import pathlib
import subprocess
import uuid

import pytest
from PIL import Image
from sqlalchemy import func, select

from genshothelpers import media
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from reviewhelpers import scene
from studio.db import tenant_session
from studio.db.models import Asset, Job
from studio.generation import events
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from studio.media.store import get_store
from studio.review import check_jobs, checks, subjects
from studio.review.models import AutoCheck, Verdict

KF_OK = {"criteria": [{"key": k, "score": 0.9, "note": "fine", "failed_tiles": []}
                      for k in ("gaze", "identity", "outfit", "props", "scale")], "notes": ""}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("STUDIO_AUTOCHECK_DEFAULT", "on")  # the product default (tests default to off)
    clear_queue()
    FAKE.reset()
    yield
    FAKE.reset()


def clip(tmp_path: pathlib.Path, seconds=5) -> bytes:
    out = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=duration={seconds}:size=320x180:rate=24", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out.read_bytes()


@pytest.fixture
def takes(person, tmp_path):
    """A stand-in `take` kind (takes-and-edits registers the real one) with a five-second fixture clip."""
    rows: dict[uuid.UUID, subjects.Subject] = {}
    before = subjects.kind_of("take")
    subjects.register("take", lambda db, i: rows.get(i), lambda db, auth, s: True)
    pid, sid, _ = scene(person)
    data = clip(tmp_path)
    aid = uuid.uuid4()
    key = f"{person.company_id}/{pid}/{aid}"
    get_store().put(key, data, "video/mp4")
    with tenant_session(person.company_id) as db:
        db.add(Asset(id=aid, company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(pid), key=key,
                     filename="take.mp4", content_type="video/mp4", size=len(data), sha256="x"))
    tid = uuid.uuid4()
    rows[tid] = subjects.Subject(kind="take", id=tid, project_id=uuid.UUID(pid), shot_id=uuid.UUID(sid), media_id=aid,
                                 label="Take 12B 1", state="ready", fps=24.0, duration=5.0, is_video=True)
    yield {"project": pid, "take": tid}
    subjects._KINDS.pop("take", None)
    if before is not None:
        subjects._KINDS["take"] = before


def checks_of(person, sid) -> list[AutoCheck]:
    with tenant_session(person.company_id) as db:
        return list(db.scalars(select(AutoCheck).where(AutoCheck.subject_id == uuid.UUID(str(sid)))
                               .order_by(AutoCheck.created_at)))


def job_of(person, c: AutoCheck) -> Job:
    with tenant_session(person.company_id) as db:
        return db.get(Job, c.job_id)


def run(pool, job_id):
    Worker([pool]).run(claim_until(pool, job_id))


def verdicts(person) -> int:
    with tenant_session(person.company_id) as db:
        return db.scalar(select(func.count()).select_from(Verdict))


# --- 7.2 ---------------------------------------------------------------------------------------------

def test_checks_default_on_in_the_product_and_off_under_test(monkeypatch, person):
    pid, _, kid = scene(person)
    assert person.client.get(f"/api/projects/{pid}/review-settings").json()["autocheck_enabled"] is True
    monkeypatch.delenv("STUDIO_AUTOCHECK_DEFAULT")
    assert checks.default_enabled() is False  # STUDIO_ENV=test: other changes' job counts stay their own
    events.output_completed("keyframe", kid)
    assert checks_of(person, kid) == []
    monkeypatch.setenv("STUDIO_ENV", "prod")
    from studio.config import get_settings
    monkeypatch.setattr(get_settings(), "env", "prod")
    assert checks.default_enabled() is True


def test_built_in_rubrics():
    kf, tk = checks.rubric("keyframe-basics"), checks.rubric("take-basics")
    assert kf["version"] == tk["version"] == 1
    assert [c["key"] for c in tk["criteria"]] == ["gaze", "identity", "outfit", "props", "scale", "morph"]
    assert "morph" not in [c["key"] for c in kf["criteria"]]
    assert checks.rubric_for("keyframe")["key"] == "keyframe-basics" and checks.rubric_for("render") is None


def test_new_keyframe_queues_a_judge_job(person):
    _, _, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    assert (c.status, c.rubric_key, c.rubric_version) == ("queued", "keyframe-basics", 1)
    job = job_of(person, c)
    assert (job.kind, job.pool, job.input) == ("review.judge", "llm", {"check_id": str(c.id)})
    events.output_completed("keyframe", kid)  # already queued: not twice
    assert len(checks_of(person, kid)) == 1


def test_checks_off_enqueue_nothing_but_a_person_can_run_one(person):
    pid, _, kid = scene(person)
    r = person.client.put(f"/api/projects/{pid}/review-settings", json={"autocheck_enabled": False})
    assert r.status_code == 200 and r.json()["autocheck_enabled"] is False
    events.output_completed("keyframe", kid)
    assert checks_of(person, kid) == []
    r = person.client.post(f"/api/review/keyframe/{kid}/autocheck")
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "queued" and len(checks_of(person, kid)) == 1


def test_framegrid_tiles_the_configured_number_of_frames(person, takes):
    person.client.put(f"/api/projects/{takes['project']}/review-settings", json={"grid_frames": 10})
    events.output_completed("take", takes["take"])
    [c] = checks_of(person, takes["take"])
    assert job_of(person, c).kind == "review.framegrid" and job_of(person, c).pool == "render"
    run("render", c.job_id)
    [c] = checks_of(person, takes["take"])
    assert c.grid_asset_id is not None
    with tenant_session(person.company_id) as db:
        a = db.get(Asset, c.grid_asset_id)
        sheet = Image.open(io.BytesIO(get_store().get(a.key)))
    assert a.content_type == "image/png" and str(a.project_id) == takes["project"]
    cols, rows = checks.grid_shape(10)
    tile_h = round(check_jobs.TILE_W * 180 / 320)
    assert (cols, rows) == (4, 3)
    assert sheet.size == (cols * check_jobs.TILE_W + (cols + 1) * check_jobs.GAP,
                          rows * (tile_h + check_jobs.LABEL_H) + (rows + 1) * check_jobs.GAP)
    judge = job_of(person, c)
    assert judge.kind == "review.judge"
    assert [t["t"] for t in judge.input["tiles"]] == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5]


def test_grid_settings_are_bounded_and_need_the_permission(person):
    pid, _, _ = scene(person)
    assert person.client.put(f"/api/projects/{pid}/review-settings", json={"grid_frames": 3}).status_code == 422
    artist = new_member(person, "artist", "Ari")
    r = artist.client.put(f"/api/projects/{pid}/review-settings", json={"autocheck_enabled": False})
    assert r.status_code == 403 and r.json()["permission"] == "review.autocheck.run"
    assert artist.client.get(f"/api/projects/{pid}/review-settings").json()["autocheck_enabled"] is True


# --- 7.3 ---------------------------------------------------------------------------------------------

def test_morph_from_3_5_s_leaves_0_to_3_5_usable(person, takes):
    person.client.put(f"/api/projects/{takes['project']}/review-settings", json={"grid_frames": 10})
    events.output_completed("take", takes["take"])
    [c] = checks_of(person, takes["take"])
    run("render", c.job_id)
    [c] = checks_of(person, takes["take"])
    answer = {"criteria": [{"key": k, "score": 0.9, "note": "holds", "failed_tiles": []}
                           for k in ("gaze", "identity", "outfit", "props", "scale")]
              + [{"key": "morph", "score": 0.3, "note": "her face melts from 3.5 s", "failed_tiles": [8, 9, 10]}],
              "notes": "Usable up to the turn."}
    FAKE.reply("review.judge", data=answer)
    run("llm", c.job_id)
    out = person.client.get(f"/api/review/take/{takes['take']}/autocheck").json()
    assert out["status"] == "done" and out["passed"] is False and out["likely_fails"] is True
    assert out["usable_spans"] == [{"start": 0.0, "end": 3.5}]
    morph = next(x for x in out["criteria"] if x["key"] == "morph")
    assert morph["failed"] and morph["failed_tiles"] == [8, 9, 10] and "3.5 s" in morph["note"]
    assert out["score"] == round((2 * .9 + 2 * .9 + .9 + .9 + .9 + 2 * .3) / 9, 4)
    assert out["grid"]["media_id"] == str(c.grid_asset_id) and out["grid"]["url"].startswith("/api/media/")
    assert [i.media_id for i in FAKE.calls[-1].images] == [str(c.grid_asset_id)]
    assert "tile 8 at 3.5 s" in FAKE.calls[-1].prompt
    assert verdicts(person) == 0


def test_gaze_fails_a_keyframe_and_it_comes_first_in_the_queue(person):
    pid, sid, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    answer = {**KF_OK, "criteria": [dict(x) for x in KF_OK["criteria"]]}
    answer["criteria"][0] = {"key": "gaze", "score": 0.1, "note": "Nell looks into the lens", "failed_tiles": []}
    FAKE.reply("review.judge", data=answer)
    run("llm", c.job_id)
    out = person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()
    gaze = out["criteria"][0]
    assert gaze["key"] == "gaze" and gaze["failed"] and gaze["note"] == "Nell looks into the lens"
    assert out["likely_fails"] and out["usable_spans"] == [] and out["rubric_key"] == "keyframe-basics"
    assert out["judge_model"] and out["trace_id"]
    assert [i.media_id for i in FAKE.calls[-1].images] == [str(subjects_media(person, kid))]
    brief = person.client.get(f"/api/review/keyframe/{kid}").json()
    assert brief["current"] is None and brief["check"]["likely_fails"] is True
    queue = person.client.get(f"/api/projects/{pid}/review-queue").json()
    assert queue["items"][0]["subject"]["id"] == kid and queue["items"][0]["likely_fails"] is True
    assert verdicts(person) == 0


def subjects_media(person, kid):
    with tenant_session(person.company_id) as db:
        return subjects.load(db, "keyframe", uuid.UUID(kid)).media_id


def test_a_passing_keyframe(person):
    _, _, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    FAKE.reply("review.judge", data=KF_OK)
    run("llm", c.job_id)
    out = person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()
    assert out["passed"] is True and out["likely_fails"] is False and out["score"] == 0.9


def test_the_fake_judge_without_a_canned_reply_passes_every_criterion(person):
    # e2e flows run the fake adapter with no judge reply: the check must pass, not fail every attempt
    _, _, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    run("llm", c.job_id)
    out = person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()
    assert out["status"] == "done" and out["passed"] is True and out["score"] == 1.0
    assert [x["key"] for x in out["criteria"]] == [k["key"] for k in checks.rubric("keyframe-basics")["criteria"]]


def test_judge_unavailable_shows_check_failed_and_can_be_rerun(person):
    _, _, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    FAKE.reply("review.judge", error="model overloaded")
    for _ in range(3):
        run("llm", c.job_id)
    out = person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()
    assert out["status"] == "failed" and "model overloaded" in out["error"]
    assert job_of(person, checks_of(person, kid)[0]).state == "failed"
    FAKE.reset()
    FAKE.reply("review.judge", data=KF_OK)
    r = person.client.post(f"/api/review/keyframe/{kid}/autocheck")
    assert r.status_code == 201 and r.json()["status"] == "queued"
    run("llm", uuid.UUID(r.json()["job_id"]))
    assert person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()["status"] == "done"
    assert verdicts(person) == 0


def test_an_incomplete_answer_fails_the_check(person):
    _, _, kid = scene(person)
    events.output_completed("keyframe", kid)
    [c] = checks_of(person, kid)
    FAKE.reply("review.judge", data={"criteria": KF_OK["criteria"][:2], "notes": ""})
    for _ in range(3):
        run("llm", c.job_id)
    out = person.client.get(f"/api/review/keyframe/{kid}/autocheck").json()
    assert out["status"] == "failed" and "left out outfit, props, scale" in out["error"]


def test_who_may_run_and_see_checks(person, other):
    pid, _, kid = scene(person)
    artist = new_member(person, "artist", "Ari")
    r = artist.client.post(f"/api/review/keyframe/{kid}/autocheck")
    assert r.status_code == 403 and r.json()["permission"] == "review.autocheck.run"
    reviewer = new_member(person, "reviewer", "Rae")
    assert reviewer.client.post(f"/api/review/keyframe/{kid}/autocheck").status_code == 201
    assert artist.client.get(f"/api/review/keyframe/{kid}/autocheck").status_code == 200
    assert other.client.get(f"/api/review/keyframe/{kid}/autocheck").status_code == 404
    assert other.client.post(f"/api/review/keyframe/{kid}/autocheck").status_code == 404


def test_score_math():
    r = checks.rubric("take-basics")
    grid = checks.tiles(5.0, 10)
    ok = {"criteria": [{"key": c["key"], "score": 1, "note": "", "failed_tiles": []} for c in r["criteria"]]}
    assert checks.score(r, ok, grid)["usable_spans"] == [{"start": 0.0, "end": 5.0}]
    mid = {"criteria": [dict(x) for x in ok["criteria"]]}
    mid["criteria"][1] = {"key": "identity", "score": 0.2, "note": "", "failed_tiles": [4, 5]}
    got = checks.score(r, mid, grid)
    assert got["usable_spans"] == [{"start": 0.0, "end": 1.5}, {"start": 2.5, "end": 5.0}] and not got["passed"]
    soft = {"criteria": [dict(x) for x in ok["criteria"]]}
    soft["criteria"][2] = {"key": "outfit", "score": 0.1, "note": "", "failed_tiles": [1]}
    got = checks.score(r, soft, grid)  # a non-critical failure lowers the score but keeps every span usable
    assert got["usable_spans"] == [{"start": 0.0, "end": 5.0}] and got["score"] == round(8.1 / 9, 4)
    whole = {"criteria": [dict(x) for x in ok["criteria"]]}
    whole["criteria"][5] = {"key": "morph", "score": 0.0, "note": "", "failed_tiles": []}
    assert checks.score(r, whole, grid)["usable_spans"] == []
    with pytest.raises(checks.JudgeError):
        checks.score(r, {"criteria": ok["criteria"] + ok["criteria"][:1]}, grid)


def test_frame_time_snaps_down_to_a_frame_and_never_past_the_last():
    assert checks.frame_time(0.8889, 8, 0.875) == 0.875     # past the last frame: the last frame
    assert checks.frame_time(0.5556, 8, 0.875) == 0.5       # the frame on screen at 0.5556 s
    assert checks.frame_time(0.29999999999999993, 10, 5.0) == 0.3  # float noise does not drop a frame
    assert checks.frame_time(1.5, 24, 4.9583) == 1.5        # already on a frame: unchanged


def test_every_tile_of_a_short_low_fps_clip_gets_a_frame(tmp_path):
    src = tmp_path / "c8.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=duration=1:size=320x180:rate=8", "-pix_fmt", "yuv420p", str(src)], check=True)
    grid = checks.tiles(check_jobs.clip_duration(src), 9)
    assert grid[-1]["t"] > 0.875  # tile 9 starts after the clip's last frame (pts 0.875)
    frames = check_jobs.sample(src, tmp_path, grid)
    assert [t for _, t in frames] == [0.0, 0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875]
    assert frames[0][0] == frames[1][0] and frames[7][0] != frames[8][0]


def test_a_normal_24fps_clip_keeps_its_grid(tmp_path):
    src = tmp_path / "c24.mp4"
    src.write_bytes(clip(tmp_path))
    grid = checks.tiles(check_jobs.clip_duration(src), 10)
    assert grid == checks.tiles(5.0, 10)
    frames = check_jobs.sample(src, tmp_path, grid)
    assert [t for _, t in frames] == [t["t"] for t in grid]
    assert all(png[:8] == b"\x89PNG\r\n\x1a\n" for png, _ in frames)
