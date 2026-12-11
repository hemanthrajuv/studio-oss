# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 8.1 (per-clip grade in renders) and 8.2 (upscale through quotes, with the mock provider)."""
import pathlib
import subprocess
import tempfile
import uuid

import pytest
from sqlalchemy import text

from editfixtures import needs_ffmpeg, store_asset
from jobhelpers import claim_until, clear_queue, job_row
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.db.models import Asset
from studio.edit.models import Render
from studio.jobs.worker import Worker
from studio.media.store import get_store
from test_edit_render import Project

pytestmark = needs_ffmpeg

# A 2-point 3D LUT that swaps red and blue (entries run red fastest, then green, then blue).
SWAP_RB = "LUT_3D_SIZE 2\n" + "".join(f"{b} {g} {r}\n" for b in (0, 1) for g in (0, 1) for r in (0, 1))


@pytest.fixture(autouse=True)
def _quiet_queue():
    clear_queue()
    yield
    clear_queue()


def mean_rgb(path: pathlib.Path, seconds: float) -> tuple[int, int, int]:
    out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{seconds}", "-i", str(path),
                          "-frames:v", "1", "-vf", "scale=1:1:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return out[0], out[1], out[2]


def asset_path(person, asset_id) -> pathlib.Path:
    with tenant_session(person.company_id) as db:
        return pathlib.Path(get_store().local_path(db.get(Asset, uuid.UUID(str(asset_id))).key))


def render_file(person, render: dict) -> pathlib.Path:
    assert render["state"] == "ready", render["error"]
    with tenant_session(person.company_id) as db:
        return asset_path(person, db.get(Render, uuid.UUID(render["id"])).asset_id)


def close(a, b, tol=6) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def edit(pr: Project, base: int, *ops) -> dict:
    r = pr.p.client.post(f"/api/timelines/{pr.tid}/edits", json={"base_version": base, "ops": list(ops)})
    assert r.status_code == 201, r.text
    clear_queue()
    return r.json()


def lut_asset(person, project_id) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "swap.cube"
        p.write_text(SWAP_RB)
        return store_asset(person.company_id, project_id, p, "text/plain")


# --- 8.1 grade ----------------------------------------------------------------------------------------------

def test_grade_changes_only_the_graded_clips(person):
    pr = Project(person)  # 10A test pattern, 12B red, 13A blue; 36 frames each at 24 fps
    mid = {"10A": 0.75, "12B": 2.25, "13A": 3.75}
    before = render_file(person, pr.render())
    base = {k: mean_rgb(before, t) for k, t in mid.items()}
    assert base["12B"][0] > 180 and base["12B"][2] < 60  # red
    edit(pr, 1, {"op": "set_grade", "clip": "12B", "grade": {"lut_asset_id": lut_asset(person, pr.project)}},
         {"op": "set_grade", "clip": "13A", "grade": {"exposure": -2}})
    after = render_file(person, pr.render())
    graded = {k: mean_rgb(after, t) for k, t in mid.items()}
    assert graded["12B"][2] > 180 and graded["12B"][0] < 60  # the LUT swapped red into blue
    assert graded["13A"][2] < base["13A"][2] - 80  # two stops down
    assert close(graded["10A"], base["10A"])  # the ungraded neighbour is unchanged


# --- 8.2 upscale ----------------------------------------------------------------------------------------------

def upscale_jobs(kind: str, **where) -> list[uuid.UUID]:
    cond = " and ".join(f"input->>'{k}' = :{k}" for k in where) or "true"
    with owner_engine().begin() as c:
        return [r[0] for r in c.execute(text(f"select id from jobs where kind = :kind and {cond} order by created_at"),
                                        {"kind": kind, **{k: str(v) for k, v in where.items()}})]


def gen_jobs(quote_id: str) -> list[uuid.UUID]:
    with owner_engine().begin() as c:
        return [r[0] for r in c.execute(text("select id from jobs where kind = 'gen.run' and input->>'quote_id' = :q"),
                                        {"q": quote_id})]


def quote(pr: Project, clips, **body):
    return pr.p.client.post(f"/api/timelines/{pr.tid}/upscale/quote",
                            json={"clips": clips, "factor": 2, "model_id": "mock:video-upscale", **body})


def prepare_inputs(upscales: list[dict]) -> None:
    for u in upscales:
        for j in upscale_jobs("edit.upscale_input", upscale_id=u["id"]):
            Worker(["render"]).run(claim_until("render", j))


def test_upscale_quote_runs_nothing_without_a_yes(person):
    pr = Project(person)
    r = quote(pr, ["12B", "13A"])
    assert r.status_code == 201, r.text
    q, ups = r.json()["quote"], r.json()["upscales"]
    assert q["state"] == "open" and float(q["total_usd"]) == 0 and q["gpu_seconds"] > 0  # local: GPU time, no cost
    assert [i["operation"] for i in q["items"]] == ["video.upscale"]
    assert [u["clip_id"] for u in ups] == ["12B", "13A"] and all(u["state"] == "quoted" for u in ups)
    assert gen_jobs(q["id"]) == []  # even a free quote waits for the yes
    no = person.client.post(f"/api/timelines/{pr.tid}/upscale", json={"quote_id": q["id"], "accept": False})
    assert no.status_code == 200 and {u["state"] for u in no.json()} == {"cancelled"}
    assert gen_jobs(q["id"]) == []
    bad = quote(pr, ["12B"], model_id="mock:video")
    assert bad.status_code == 422 and bad.json()["error"] == "not_an_upscaler"
    assert quote(pr, ["m1"]).json()["error"] == "not_a_take"
    artist = new_member(person, "artist", "Ari")
    r = artist.client.post(f"/api/timelines/{pr.tid}/upscale/quote",
                           json={"clips": ["12B"], "factor": 2, "model_id": "mock:video-upscale"})
    assert r.status_code == 403


def test_upscale_bakes_grade_adds_a_take_version_and_keeps_the_original(person):
    from studio.takes.models import Take
    pr = Project(person)
    v = edit(pr, 1, {"op": "set_grade", "clip": "12B", "grade": {"exposure": -2}})["version"]
    r = quote(pr, ["12B"]).json()
    q, (u,) = r["quote"], r["upscales"]
    early = person.client.post(f"/api/timelines/{pr.tid}/upscale", json={"quote_id": q["id"], "accept": True})
    assert early.status_code == 409 and early.json()["error"] == "input_not_ready"
    prepare_inputs([u])
    src = asset_path(person, pr.media["12B"])
    assert person.client.get(f"/api/timelines/{pr.tid}/upscales").json()[0]["input_ready"] is True
    baked = asset_path(person, _input_id(person, u["id"]))
    assert mean_rgb(baked, 0.5)[0] < mean_rgb(src, 0.5)[0] - 80  # the grade is in the input
    ok = person.client.post(f"/api/timelines/{pr.tid}/upscale", json={"quote_id": q["id"], "accept": True})
    assert ok.status_code == 200, ok.text
    (running,) = ok.json()
    assert running["state"] == "running" and running["job_id"]
    Worker(["gen"]).run(claim_until("gen", uuid.UUID(running["job_id"])))
    (done,) = person.client.get(f"/api/timelines/{pr.tid}/upscales").json()
    assert done["state"] == "ready" and done["result_take_id"], done
    with tenant_session(person.company_id) as db:
        new, orig = db.get(Take, uuid.UUID(done["result_take_id"])), db.get(Take, uuid.UUID(pr.takes["12B"]))
        assert (new.relation, new.parent_take_id, new.model_id, new.shot_id) == (
            "upscale", orig.id, "mock:video-upscale", orig.shot_id)
        assert new.n == orig.n + 1 and new.width == 640 and new.state == "ready"
        assert new.ops["grade_baked"]["exposure"] == -2 and new.ops["factor"] == 2
        assert str(orig.media_id) == pr.media["12B"] and orig.state == "ready"  # original untouched
    tl = person.client.get(f"/api/projects/{pr.project}/timeline").json()
    assert tl["version"] == v  # an upscale never edits the timeline by itself
    r = person.client.post(f"/api/upscales/{done['id']}/use", json={"use": "upscaled", "base_version": v})
    assert r.status_code == 201, r.text
    clip = next(c for t in r.json()["doc"]["tracks"] for c in t["clips"] if c["id"] == "12B")
    assert clip["source"]["take_id"] == done["result_take_id"] and clip["grade"] is None
    assert (clip["src_in"], clip["src_out"]) == (0, 36)
    assert any(a.get("take_id") == pr.takes["12B"] for a in clip["alternates"])
    back = person.client.post(f"/api/upscales/{done['id']}/use", json={"use": "original", "base_version": v + 1})
    clip = next(c for t in back.json()["doc"]["tracks"] for c in t["clips"] if c["id"] == "12B")
    assert clip["source"]["take_id"] == pr.takes["12B"] and clip["grade"]["exposure"] == -2


def _input_id(person, upscale_id: str) -> str:
    from studio.edit.models import ClipUpscale
    with tenant_session(person.company_id) as db:
        return db.get(ClipUpscale, uuid.UUID(upscale_id)).quote["input_asset_id"]


def test_upscale_provider_error_is_shown_and_the_timeline_is_unchanged(person):
    from studio.takes.models import Take
    pr = Project(person)
    before = person.client.get(f"/api/projects/{pr.project}/timeline").json()
    r = quote(pr, ["13A"]).json()
    prepare_inputs(r["upscales"])
    (running,) = person.client.post(f"/api/timelines/{pr.tid}/upscale",
                                    json={"quote_id": r["quote"]["id"], "accept": True}).json()
    with owner_engine().begin() as c:  # a charged refusal is final (an uncharged one would be retried)
        c.execute(text("update jobs set input = jsonb_set(input, '{request,params}', (input->'request'->'params') "
                       "|| '{\"mock_fail\": \"upscaler: CUDA out of memory\", \"mock_charged\": true}') "
                       "where id = :j"), {"j": running["job_id"]})
    Worker(["gen"]).run(claim_until("gen", uuid.UUID(running["job_id"])))
    assert job_row(person, uuid.UUID(running["job_id"])).state == "failed"
    (u,) = person.client.get(f"/api/timelines/{pr.tid}/upscales").json()
    assert u["state"] == "failed" and "CUDA out of memory" in u["error"] and u["result_take_id"] is None
    after = person.client.get(f"/api/projects/{pr.project}/timeline").json()
    assert after["version"] == before["version"] and after["doc"] == before["doc"]
    with tenant_session(person.company_id) as db:
        assert db.scalar(text("select count(*) from takes where relation = 'upscale'")) == 0
        assert db.get(Take, uuid.UUID(pr.takes["13A"])).state == "ready"


def test_expired_upscale_quote_is_reoffered_and_the_new_one_runs(person):
    pr = Project(person)
    r = quote(pr, ["10A"]).json()
    prepare_inputs(r["upscales"])
    with owner_engine().begin() as c:
        c.execute(text("update quotes set expires_at = now() - interval '1 minute' where id = :q"),
                  {"q": r["quote"]["id"]})
    old = person.client.post(f"/api/timelines/{pr.tid}/upscale", json={"quote_id": r["quote"]["id"], "accept": True})
    assert old.status_code == 409 and old.json()["error"] == "quote_expired"
    fresh = old.json()["new_quote_id"]
    assert gen_jobs(r["quote"]["id"]) == [] and gen_jobs(fresh) == []
    ok = person.client.post(f"/api/timelines/{pr.tid}/upscale", json={"quote_id": fresh, "accept": True})
    assert ok.status_code == 200, ok.text
    assert ok.json()[0]["quote_id"] == fresh and len(gen_jobs(fresh)) == 1
