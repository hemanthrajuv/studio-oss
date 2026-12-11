# SPDX-License-Identifier: AGPL-3.0-or-later
"""6.1 and 6.2: the beat-grid analysis job on a generated click track, the project grid, snapping and
undo through the API."""
import uuid

import pytest
from sqlalchemy import text

from audiofixtures import click_track, wav_bytes
from jobhelpers import clear_queue, job_row, wait_for
from peoplehelpers import new_member
from studio.db import tenant_session
from studio.jobs.worker import Worker
from studio.preproduction.models import Shot

CLICK = wav_bytes(click_track(bpm=120, beats_per_bar=4, bars=10, lead_in=0.5))


@pytest.fixture(autouse=True)
def _queue():
    clear_queue()
    yield


def upload(person, pid, name, data, ctype):
    r = person.client.post(f"/api/projects/{pid}/assets", files={"file": (name, data, ctype)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def analysed_track(person, pid, data=CLICK):
    media = upload(person, pid, "click.wav", data, "audio/wav")
    r = person.client.post(f"/api/projects/{pid}/music-tracks", json={"media_id": media, "title": "Click"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["track"]["state"] == "queued" and body["job"]["kind"] == "beatgrid.analyze"
    assert body["job"]["pool"] == "render"
    with Worker(["render"], poll=0.05):
        wait_for(lambda: job_row(person, body["job"]["id"]).state in ("succeeded", "failed"), timeout=600)
    assert job_row(person, body["job"]["id"]).state == "succeeded", job_row(person, body["job"]["id"]).error
    t = person.client.get(f"/api/music-tracks/{body['track']['id']}").json()
    return t


@pytest.fixture(scope="module")
def analysed(database):
    from conftest import Person
    p = Person()
    assert p.signup().status_code == 201
    project = p.project("Music video")
    return p, project, analysed_track(p, project["id"])


def test_click_track_tempo_and_downbeats(analysed):
    _, _, t = analysed
    assert t["state"] == "ready" and t["time_signature"] == "4/4"
    assert abs(t["tempo_bpm"] - 120) <= 1
    beats, downs = t["beats"], t["downbeats"]
    # downbeats are every fourth beat, on the accented clicks (0.5 s lead-in, a bar every 2 s)
    first = beats.index(downs[0])
    assert downs == beats[first::4]
    assert all(abs(((d - 0.5) / 2.0) - round((d - 0.5) / 2.0)) < 0.02 for d in downs)
    assert t["bar_count"] == len(downs) >= 8
    assert t["vocal_method"] == "estimate" and t["vocal_regions"] == []


def test_not_audio_is_refused_before_a_job(person):
    project = person.project()
    pid = project["id"]
    png = upload(person, pid, "frame.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")
    r = person.client.post(f"/api/projects/{pid}/music-tracks", json={"media_id": png})
    assert r.status_code == 422 and r.json()["error"] == "not_audio"
    with tenant_session(person.company_id) as db:
        n = db.execute(text("select count(*) from jobs where project_id = :p and kind = 'beatgrid.analyze'"),
                       {"p": pid}).scalar()
        assert n == 0
        assert db.execute(text("select count(*) from music_tracks where project_id = :p"), {"p": pid}).scalar() == 0


def test_unreadable_audio_fails_the_track_without_retry(person):
    project = person.project()
    pid = project["id"]
    silence = wav_bytes(click_track(bars=1)[:2000])  # under a second
    media = upload(person, pid, "short.wav", silence, "audio/wav")
    body = person.client.post(f"/api/projects/{pid}/music-tracks", json={"media_id": media}).json()
    with Worker(["render"], poll=0.05):
        wait_for(lambda: job_row(person, body["job"]["id"]).state in ("succeeded", "failed"), timeout=300)
    t = person.client.get(f"/api/music-tracks/{body['track']['id']}").json()
    assert t["state"] == "failed" and "too short" in t["error"]


def test_reviewer_cannot_add_a_track(person):
    reviewer = new_member(person, "reviewer", "Rae")
    project = person.project()
    media = upload(person, project["id"], "click.wav", CLICK[:50_000], "audio/wav")
    r = reviewer.client.post(f"/api/projects/{project['id']}/music-tracks", json={"media_id": media})
    assert r.status_code == 403 and r.json()["permission"] == "content.edit"


# ---------------------------------------------------------------- 6.2 grid and snapping

def make_shots(person, pid, seconds, keep=()):
    ids = []
    with tenant_session(person.company_id) as db:
        for i, s in enumerate(seconds):
            shot = Shot(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(pid), code=f"1{chr(65 + i)}",
                        position=i, seconds=s, keep_length=i in keep)
            db.add(shot)
            db.flush()
            ids.append(str(shot.id))
    return ids


def shot_seconds(person, pid):
    return [s["seconds"] for s in person.client.get(f"/api/projects/{pid}/shots").json()]


def test_grid_offset_and_marks(analysed):
    p, project, t = analysed
    pid = project["id"]
    r = p.client.put(f"/api/projects/{pid}/beat-grid", json={"track_id": t["id"], "offset_s": 2.0})
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["offset_s"] == 2.0 and g["beats"][0] >= 0
    assert all(abs((b + 2.0) - s) < 1e-3 for b, s in zip(g["beats"], [x for x in t["beats"] if x >= 2.0]))
    assert p.client.get(f"/api/projects/{pid}/beat-grid").json() == g


def test_snap_to_bars_keep_length_and_undo(analysed):
    p, project, t = analysed
    pid = project["id"]
    p.client.put(f"/api/projects/{pid}/beat-grid", json={"track_id": t["id"], "offset_s": 0.5})
    ids = make_shots(p, pid, [2.3, 1.3, 3.1, 0.3], keep={1})
    before = shot_seconds(p, pid)
    r = p.client.post(f"/api/projects/{pid}/beat-grid/snap", json={"to": "bars"})
    assert r.status_code == 200, r.text
    snapped = shot_seconds(p, pid)
    assert snapped[1] == 1.3  # keep length
    g = p.client.get(f"/api/projects/{pid}/beat-grid").json()
    beat = 60 / t["tempo_bpm"]
    cuts, at = [], 0.0
    for s in snapped:
        at += s
        cuts.append(at)
    assert min(abs(cuts[0] - d) for d in g["downbeats"]) < 0.01   # first cut on a downbeat
    assert min(abs(cuts[2] - d) for d in g["downbeats"]) < 0.01   # after the kept shot, back on a bar
    assert all(s >= beat - 0.01 for s in snapped)                  # nothing shorter than one beat
    assert min(abs(cuts[3] - b) for b in g["beats"]) < 0.01        # the short last shot lands on a beat
    changed = {c["shot_id"] for c in r.json()["changes"]}
    assert ids[1] not in changed and changed
    revs = p.client.get(f"/api/shots/{ids[0]}/revisions").json()
    assert revs[-1]["reason"] == "snap" and revs[-1]["before"]["seconds"] == 2.3
    u = p.client.post(f"/api/projects/{pid}/beat-grid/snap/undo")
    assert u.status_code == 200, u.text
    assert shot_seconds(p, pid) == before
    assert p.client.post(f"/api/projects/{pid}/beat-grid/snap/undo").json()["error"] == "nothing_to_undo"


def test_snap_needs_a_grid(person):
    project = person.project()
    r = person.client.post(f"/api/projects/{project['id']}/beat-grid/snap", json={"to": "bars"})
    assert r.status_code == 409 and r.json()["error"] == "no_grid"
