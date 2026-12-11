# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared setup for the cards, library and shot tests (pp2): a project with an approved breakdown made by
the breakdown job from the fixture (fake model), cards set up, cards drafted and approved."""
import copy
import json
import uuid
from pathlib import Path

from jobhelpers import clear_queue, job_row, wait_for
from studio.db import tenant_session
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from studio.preproduction.breakdown.service import JOB as BREAKDOWN_JOB
from studio.preproduction.cards import JOB as CARD_JOB
from studio.writing import docs
from studio.writing.models import WorkItem, WorkVersion
from test_breakdown import with_script

FIX = Path(__file__).parent / "fixtures" / "preproduction"
DATA = json.loads((FIX / "breakdown.json").read_text())
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40


def api(project, tail):
    return f"/api/projects/{project['id']}{tail}"


def data(**changes):
    d = copy.deepcopy(DATA)
    d.update(changes)
    return d


def wait_job(person, job_id, expect="succeeded"):
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"), timeout=30)
    row = job_row(person, job_id)
    assert row.state == expect, row.error
    return row


def run_breakdown(person, project, bd=None):
    FAKE.reply(BREAKDOWN_JOB, data=copy.deepcopy(bd or DATA))
    r = person.client.post(api(project, "/breakdown/runs"), json={})
    assert r.status_code == 202, r.text
    wait_job(person, r.json()["id"])
    return person.client.get(api(project, "/breakdown")).json()


def approve_latest_breakdown(person, project):
    """Approve the latest breakdown version (directly: the breakdown's approve route is pp1's 2.5)."""
    with tenant_session(person.company_id) as db:
        it = db.query(WorkItem).filter_by(project_id=uuid.UUID(project["id"]), kind="breakdown", key="").one()
        v = docs.latest(db, it.id)
        docs.approve(db, it, v, uuid.UUID(person.me["user"]["id"]))
        return str(v.id)


def with_breakdown(person, bd=None):
    """A project with the fixture script approved and the fixture breakdown approved."""
    clear_queue()
    project, _ = with_script(person)
    run_breakdown(person, project, bd)
    approve_latest_breakdown(person, project)
    return project


def setup_cards(person, project):
    r = person.client.post(api(project, "/cards/setup"))
    assert r.status_code == 200, r.text
    return r.json()


def draft(person, project, key, *, text=None, data=None, expect="succeeded"):
    FAKE.reply(CARD_JOB, text=text, data=data)
    r = person.client.post(api(project, f"/cards/{key}/drafts"), json={})
    assert r.status_code == 202, r.text
    row = wait_job(person, r.json()["id"], expect)
    return row.result


def approve(person, project, version_id):
    r = person.client.post(api(project, f"/versions/{version_id}/approve"))
    assert r.status_code == 200, r.text
    return r.json()


def card(person, project, key):
    r = person.client.get(api(project, f"/cards/{key}"))
    assert r.status_code == 200, r.text
    return r.json()


def upload_png(person, project, name="pic.png"):
    r = person.client.post(api(project, "/assets"), files={"file": (name, PNG, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def version(person, version_id) -> WorkVersion:
    with tenant_session(person.company_id) as db:
        return db.get(WorkVersion, uuid.UUID(version_id))


def plan(beat_id, **over):
    p = {"beat_id": beat_id, "action": f"Mom lifts the lamp ({beat_id})", "size": "medium", "angle": "eye level",
         "lens_mm": 35, "move": "static", "light": "lamp light, coal black", "keyframe_prompt": f"a lamp {beat_id}",
         "motion_prompt": "the lamp sways", "seconds": 4, "transition_in": "cut", "transition_out": "cut",
         "keyframe_origin": "new"}
    p.update(over)
    return p


def scene_data(beats, **over):
    d = {"job": "She expects the cage; it is empty.", "blocking": "Mom at the door.", "beats": beats,
         "sound": "wind", "continuity": "lamp lit"}
    d.update(over)
    return d


def approved_scene_card(person, project, scene="1", plans=None):
    """Draft and approve a scene card with the given plans (default one per fixture beat)."""
    beats = [b["id"] for a in DATA["acts"] for s in a["scenes"] if s["id"] == scene for b in s["beats"]]
    res = draft(person, project, f"scene:{scene}", data=scene_data(plans or [plan(b) for b in beats]))
    approve(person, project, res["version_id"])
    return res["version_id"]
