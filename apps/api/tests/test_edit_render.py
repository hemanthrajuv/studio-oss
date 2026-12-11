# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 3.1-3.3: proxies, the ffmpeg graph builder (argument lists only) and timeline renders
(preview and master, frame-exact length, lineage, a missing source failing by clip with nothing stored)."""
import pathlib
import uuid

import pytest
from sqlalchemy import func, select

from editfixtures import lavfi_asset, make_av, needs_ffmpeg, shot, take, tone_asset
from jobhelpers import claim_until, clear_queue, job_row
from studio.db import tenant_session
from studio.db.models import Asset, Job
from studio.edit import doc, ffmpeg
from studio.edit.models import MediaProxy, Render
from studio.jobs.worker import Worker
from studio.takes import ops

pytestmark = needs_ffmpeg


@pytest.fixture(autouse=True)
def _quiet_queue():
    clear_queue()
    yield
    clear_queue()


def _ids(n: int) -> list[str]:
    return [str(uuid.uuid4()) for _ in range(n)]


def three_clips(text: str | None = None) -> doc.Timeline:
    a, b, v = _ids(3)
    return doc.parse({
        "schema": "studio.timeline/1", "fps": [24, 1], "width": 320, "height": 180, "tracks": [
            {"id": "V1", "kind": "video", "clips": [
                {"id": "c1", "source": {"type": "take", "take_id": a}, "src_in": 0, "src_out": 48, "at": 0,
                 "text": text},
                {"id": "c2", "source": {"type": "take", "take_id": b}, "src_in": 12, "src_out": 60, "at": 60,
                 "grade": {"exposure": 0.5}},
                {"id": "c3", "source": {"type": "take", "take_id": a}, "src_in": 24, "src_out": 72, "at": 108}]},
            {"id": "A1", "kind": "voice", "clips": [
                {"id": "v1", "source": {"type": "asset", "asset_id": v}, "src_in": 0, "src_out": 24, "at": 30,
                 "text": text}]},
            {"id": "A2", "kind": "music", "clips": []}, {"id": "A3", "kind": "effects", "clips": []}]})


PATHS = {k: pathlib.Path(f"/tmp/x/{k}.mp4") for k in ("c1", "c2", "c3", "v1")}


def _graph(argv: list[str]) -> str:
    return argv[argv.index("-filter_complex") + 1]


def test_argv_for_three_clips_is_a_list_with_frame_exact_trims_and_black_gaps():
    tl = three_clips()
    out = ffmpeg.Output(width=320, height=180, fps=(24, 1), loudness={"i": -14, "tp": -1, "lra": 11})
    argv = ffmpeg.final_argv(tl, PATHS, pathlib.Path("/tmp/x/mix.wav"), out, pathlib.Path("/tmp/x/o.mp4"))
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    assert argv.count("-i") == 4  # three clips and the mix
    g = _graph(argv)
    assert "[0:v]fps=24/1,trim=start_frame=0:end_frame=48," in g
    assert "[1:v]fps=24/1,trim=start_frame=12:end_frame=60," in g and "exposure=exposure=0.5" in g
    assert "[2:v]fps=24/1,trim=start_frame=24:end_frame=72," in g
    assert "color=c=black:s=320x180:r=24/1,trim=end_frame=12," in g  # the gap 48..60
    assert "concat=n=4:v=1:a=0" in g
    assert argv[argv.index("-frames:v") + 1] == "156"
    mix = ffmpeg.mix_argv(tl, PATHS, pathlib.Path("/tmp/x/mix.wav"))
    mg = _graph(mix)
    assert "atrim=start_sample=0:end_sample=48000" in mg and "adelay=delays=60000S:all=1" in mg
    assert "anullsrc" not in mg and "whole_len=312000" in mg


def test_clip_text_with_quotes_colons_and_semicolons_cannot_reach_the_graph():
    nasty = "it's [a]: b; c=d, e'f [out] ; drawtext=text='x'"
    plain, evil = three_clips(), three_clips(nasty)
    out = ffmpeg.Output(width=320, height=180, fps=(24, 1))
    for build in (lambda tl: ffmpeg.final_argv(tl, PATHS, pathlib.Path("/tmp/x/m.wav"), out,
                                               pathlib.Path("/tmp/x/o.mp4")),
                  lambda tl: ffmpeg.mix_argv(tl, PATHS, pathlib.Path("/tmp/x/m.wav"))):
        a, b = build(plain), build(evil)
        assert a == b  # the document's text changes nothing
        assert not any(nasty in x or "drawtext" in x for x in b)


def test_unsafe_lut_paths_are_refused():
    with pytest.raises(ValueError):
        ffmpeg._path_opt(pathlib.Path("/tmp/a:b;c.cube"))


def test_render_lasts_exactly_the_timeline_length(tmp_path):
    a = make_av(tmp_path / "a.mp4", 3, 24)
    b = make_av(tmp_path / "b.mp4", 3, 30, colour="red")  # conformed from 30 fps
    paths = {"c1": a, "c2": b, "c3": a, "v1": a}
    from studio.edit.render import render_files
    res = render_files(None, three_clips(), paths, {"width": 320, "height": 180, "fps": [24, 1], "aspect": "pad",
                                                    "video": {"codec": "h264", "crf": 30},
                                                    "audio": {"codec": "aac", "bitrate_kbps": 96},
                                                    "loudness": {"i": -14, "tp": -1, "lra": 11}}, tmp_path)
    assert res.frames == 156
    assert ops.probe(res.path).frames == 156


# --- through the job ---------------------------------------------------------------------------------

class Project:
    def __init__(self, person, fps: int = 24):
        self.p = person
        self.project = person.project("Render")["id"]
        self.shots, self.takes, self.media = {}, {}, {}
        for i, (code, colour) in enumerate((("10A", None), ("12B", "red"), ("13A", "blue"))):
            sid = shot(person, self.project, code, i)
            m = lavfi_asset(person, self.project, seconds=2, fps=fps, colour=colour)
            self.shots[code], self.media[code] = sid, m
            self.takes[code] = take(person, self.project, sid, m, seconds=2, fps=fps)
        self.tid = person.client.get(f"/api/projects/{self.project}/timeline").json()["id"]
        ops_ = [{"op": "insert", "track": "V1", "id": code, "shot_id": self.shots[code],
                 "source": {"type": "take", "take_id": self.takes[code]}, "src_in": 0, "src_out": 36, "at": i * 36}
                for i, code in enumerate(self.takes)]
        music = tone_asset(person, self.project, seconds=6, freq=220)
        ops_.append({"op": "insert", "track": "A2", "id": "m1", "source": {"type": "asset", "asset_id": music},
                     "src_in": 0, "src_out": 108, "at": 0})
        r = person.client.post(f"/api/timelines/{self.tid}/edits", json={"base_version": 0, "ops": ops_})
        assert r.status_code == 201, r.text
        clear_queue()  # proxies queued by the save; these tests run renders only

    def render(self, purpose="preview", **body) -> dict:
        r = self.p.client.post(f"/api/timelines/{self.tid}/renders", json={"purpose": purpose, **body})
        assert r.status_code == 202, r.text
        out = r.json()
        Worker(["render"]).run(claim_until("render", uuid.UUID(out["job_id"])))
        return self.p.client.get(f"/api/renders/{out['id']}").json()


def _assets(person) -> int:
    with tenant_session(person.company_id) as db:
        return db.scalar(select(func.count()).select_from(Asset))


def test_preview_and_master_renders(person):
    pr = Project(person)
    prev = pr.render("preview")
    assert prev["state"] == "ready", prev["error"]
    assert prev["duration_frames"] == 108 and prev["version"] == 1 and prev["preset_key"] == "review_proxy"
    size = person.client.get(f"/api/projects/{pr.project}/timeline").json()["doc"]
    assert prev["settings"]["output"]["height"] == min(720, size["height"]) and prev["media"]["url"]
    master = pr.render("master")
    assert master["state"] == "ready", master["error"]
    assert master["duration_frames"] == 108 and master["settings"]["output"]["width"] == size["width"]
    assert master["lufs_i"] is not None and abs(master["lufs_i"] + 14) <= 1 and master["true_peak_db"] <= -1
    assert "-filter_complex" in master["ffmpeg_cmd"]
    # lineage: each clip's source take, number and shot
    by_clip = {c["clip_id"]: c for c in master["clips"]}
    assert by_clip["12B"]["take_id"] == pr.takes["12B"] and by_clip["12B"]["take_n"] == 1
    assert by_clip["12B"]["shot_code"] == "12B" and by_clip["12B"]["model_id"] == "mock:video"
    assert by_clip["m1"]["track"] == "A2"
    listed = person.client.get(f"/api/timelines/{pr.tid}/renders").json()
    assert [r["purpose"] for r in listed] == ["master", "preview"]


def test_missing_source_fails_naming_the_clip_and_stores_nothing(person):
    pr = Project(person)
    from studio.media.store import get_store
    with tenant_session(person.company_id) as db:
        key = db.get(Asset, uuid.UUID(pr.media["12B"])).key
    p = get_store().local_path(key)
    pathlib.Path(p).write_bytes(b"not a video")
    before = _assets(person)
    r = pr.render("master")
    assert r["state"] == "failed" and "12B" in r["error"] and r["media"] is None
    assert _assets(person) == before
    with tenant_session(person.company_id) as db:
        assert db.get(Render, uuid.UUID(r["id"])).asset_id is None
        assert job_row(person, uuid.UUID(r["job_id"])).state == "failed"


def test_a_playlist_disguised_as_a_take_is_refused(person):
    """An "mp4" that is really an HLS or ffconcat list must not make ffmpeg read other files or URLs."""
    pr = Project(person)
    from studio.media.store import get_store
    with tenant_session(person.company_id) as db:
        key = db.get(Asset, uuid.UUID(pr.media["13A"])).key
    pathlib.Path(get_store().local_path(key)).write_text("ffconcat version 1.0\nfile '/etc/hosts'\n")
    r = pr.render("master")
    assert r["state"] == "failed" and "13A" in r["error"] and r["media"] is None


def test_every_input_is_guarded():
    argv = ffmpeg.final_argv(three_clips(), PATHS, pathlib.Path("/tmp/x/m.wav"),
                             ffmpeg.Output(width=320, height=180, fps=(24, 1)), pathlib.Path("/tmp/x/o.mp4"))
    starts = [i for i, a in enumerate(argv) if a == "-i"]
    assert starts and all(argv[i - 4:i] == ffmpeg.INPUT_GUARD for i in starts)


def test_renders_need_timeline_edit_and_members_can_view(person):
    from peoplehelpers import new_member
    pr = Project(person)
    reviewer = new_member(person, "reviewer", "Rhea")
    r = reviewer.client.post(f"/api/timelines/{pr.tid}/renders", json={"purpose": "preview"})
    assert r.status_code == 403 and r.json()["permission"] == "timeline.edit"
    assert reviewer.client.get(f"/api/timelines/{pr.tid}/renders").status_code == 200


def test_proxy_on_approval_has_the_source_frame_count(person):
    pr = Project(person, fps=24)
    r = person.client.post(f"/api/review/take/{pr.takes['10A']}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201, r.text
    with tenant_session(person.company_id) as db:
        job = db.scalar(select(Job).where(Job.kind == "media.proxy", Job.state == "queued"))
    assert job is not None and job.input["asset_id"] == pr.media["10A"]
    Worker(["render"]).run(claim_until("render", job.id))
    with tenant_session(person.company_id) as db:
        rows = {p.kind: p for p in db.scalars(select(MediaProxy).where(
            MediaProxy.asset_id == uuid.UUID(pr.media["10A"])))}
        assert set(rows) == {"proxy540", "thumbs", "waveform"}
        assert rows["proxy540"].duration_frames == 48 and float(rows["proxy540"].fps) == 24.0
        proxy_key = db.get(Asset, rows["proxy540"].asset_ref).key
        assert rows["thumbs"].data["count"] == 2 and len(rows["waveform"].data["peaks"]) == 200
    from studio.media.store import get_store
    info = ops.probe(get_store().local_path(proxy_key))
    assert info.frames == 48 and info.height == 540
    # a second approval does not queue the same proxy again
    from studio.edit import render
    with tenant_session(person.company_id) as db:
        assert render.want_proxy(db, uuid.UUID(person.company_id), uuid.UUID(pr.project),
                                 uuid.UUID(pr.media["10A"]), (24, 1)) is False
    # the preview render now reads the proxy for that clip
    prev = pr.render("preview")
    assert prev["state"] == "ready" and prev["duration_frames"] == 108
