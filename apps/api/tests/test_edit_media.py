# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /timelines/{id}/media: what the Edit tab plays and draws per source (originals until proxies are made,
then the 540p proxy, thumbnail sprite and waveform), with guests limited to their shared shots."""

import pytest
from sqlalchemy import select

from editfixtures import needs_ffmpeg
from jobhelpers import claim_until, clear_queue
from studio.db import tenant_session
from studio.db.models import Job
from studio.jobs.worker import Worker
from test_edit_guests import setup  # noqa: F401 - fixture: Project with 10A and 12B shared to a client
from test_edit_render import Project

pytestmark = needs_ffmpeg


@pytest.fixture(autouse=True)
def _quiet_queue():
    clear_queue()
    yield
    clear_queue()


def test_media_originals_then_proxies(person):
    pr = Project(person)  # 10A, 12B, 13A (2 s, 36 frames used each) and a 6 s music asset
    m = person.client.get(f"/api/timelines/{pr.tid}/media").json()
    assert m["version"] == 1 and m["fps"] == [24, 1]
    src = m["sources"]
    assert set(src) == {*pr.takes.values(), *[k for k, v in src.items() if v["kind"] == "asset"]}
    t = src[pr.takes["12B"]]
    assert t["kind"] == "take" and t["shot_code"] == "12B" and t["media_id"] == pr.media["12B"]
    assert t["original_url"].startswith("/") and t["proxy_url"] is None and t["thumbs"] is None
    assert t["duration_frames"] == 48 and t["waveform"] is None
    (music,) = [v for v in src.values() if v["kind"] == "asset"]
    assert music["duration_frames"] == 144 and music["original_url"]
    r = person.client.post(f"/api/review/take/{pr.takes['12B']}/verdict", json={"verdict": "approved"})
    assert r.status_code == 201, r.text
    with tenant_session(person.company_id) as db:
        job = db.scalar(select(Job).where(Job.kind == "media.proxy", Job.state == "queued"))
    Worker(["render"]).run(claim_until("render", job.id))
    t = person.client.get(f"/api/timelines/{pr.tid}/media").json()["sources"][pr.takes["12B"]]
    assert t["proxy_url"] and t["proxy_url"] != t["original_url"] and t["duration_frames"] == 48
    assert t["thumbs"] == {**t["thumbs"], "cols": 2, "rows": 1, "count": 2, "every_s": 1, "w": 160, "h": 90}
    assert t["waveform_rate"] == 100 and len(t["waveform"]) >= 190
    assert person.client.get(t["proxy_url"]).status_code in (200, 302)
    assert person.client.get(f"/api/timelines/{pr.tid}/media?version=9").status_code == 404


def test_media_for_guests_is_their_shared_shots_only(person, setup):  # noqa: F811
    pr, client = setup
    m = client.client.get(f"/api/timelines/{pr.tid}/media")
    assert m.status_code == 200, m.text
    src = m.json()["sources"]
    assert set(src) == {pr.takes["10A"], pr.takes["12B"]}  # no 13A, no unshared music
    assert all(v["kind"] == "take" for v in src.values())
