# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 7 with the fake language model and the fake sandbox: a blocking script is written, checked,
rendered and attached as a composition reference; refused, timed-out, revised and hand-edited runs."""
import uuid

import pytest
from sqlalchemy import select

from genshothelpers import scene_12b
from jobhelpers import claim_until, clear_queue
from peoplehelpers import new_member
from studio.db import tenant_session
from studio.db.models import Asset
from studio.generation.models import ShotReference
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE as LLM
from studio.takes import blocking
from studio.takes.models import BlockingRun
from studio.takes.sandbox import FAKE as SANDBOX

GOOD = """import bpy
import math

for ob in list(bpy.data.objects):
    bpy.data.objects.remove(ob)
bpy.ops.mesh.primitive_plane_add(size=20)
bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=1.75, location=(0, 0, 0.875))
bpy.context.active_object.name = "Nell"
bpy.ops.object.camera_add(location=(0, -4, 1.6), rotation=(math.radians(90), 0, 0))
cam = bpy.context.active_object
cam.name = "Camera"
cam.data.lens = 35
scene = bpy.context.scene
scene.camera = cam
scene.render.resolution_x = 960
scene.render.resolution_y = 540
scene.render.filepath = "/out/still.png"
bpy.ops.render.render(write_still=True)
"""
SNEAKY = "import bpy\nimport socket\nsocket.create_connection(('example.com', 80))\n"


@pytest.fixture
def s(person):
    clear_queue()
    LLM.reset()
    SANDBOX.reset()
    LLM.reply(blocking.FEATURE, data={"script": GOOD, "notes": "Nell at centre, camera at eye height"})
    yield scene_12b(person)
    LLM.reset()
    SANDBOX.reset()


def run_job(pool, job_id):
    Worker([pool]).run(claim_until(pool, uuid.UUID(str(job_id))))


def row(person, run_id) -> BlockingRun:
    with tenant_session(person.company_id) as db:
        return db.get(BlockingRun, uuid.UUID(str(run_id)))


def draft(person, s, **body):
    r = person.client.post(f"/api/shots/{s.shot_id}/blocking", json=body)
    assert r.status_code == 202, r.text
    return r.json()


def write_and_render(person, s, **body):
    run = draft(person, s, **body)
    run_job("llm", run["job_id"])
    after = row(person, run["id"])
    if after.state == "rendering":
        run_job("render", after.job_id)
    return row(person, run["id"])


def test_blocking_renders_and_attaches_as_a_composition_reference(person, s):
    r = write_and_render(person, s)
    assert r.state == "rendered" and r.n == 1 and r.origin == "model" and r.script == GOOD
    assert r.notes == "Nell at centre, camera at eye height" and r.render_kind == "still"
    assert SANDBOX.calls == [{"script": GOOD, "render_kind": "still", "fps": 24}]
    with tenant_session(person.company_id) as db:
        ref = db.get(ShotReference, r.reference_id)
        assert ref.role == "composition" and ref.source_kind == "upload" and ref.note == "Blocking v1"
        assert str(ref.shot_id) == s.shot_id and ref.media_id in r.output_media_ids
        assert db.get(Asset, ref.media_id).content_type == "image/png"
    refs = person.client.get(f"/api/shots/{s.shot_id}/references").json()["references"]
    assert any(x["role"] == "composition" and x["note"] == "Blocking v1" for x in refs)
    listed = person.client.get(f"/api/shots/{s.shot_id}/blocking").json()
    assert [x["n"] for x in listed] == [1] and listed[0]["reference_id"] == str(r.reference_id)


def test_the_fake_model_without_a_canned_reply_writes_a_script_the_allowlist_accepts(person, s):
    """The e2e stack's fake model answers blocking.script on its own (the allowlist stays as strict)."""
    LLM.reset()
    r = write_and_render(person, s)
    assert r.state == "rendered", (r.state, r.error)
    assert r.script.startswith("import bpy") and SANDBOX.calls[0]["script"] == r.script


def test_the_brief_carries_the_shot_plan(person, s):
    with tenant_session(person.company_id) as db:
        from studio.preproduction.models import Shot
        plan = blocking.shot_plan(db, db.get(Shot, uuid.UUID(s.shot_id)))
    assert plan["code"] == "12B" and plan["lens_mm"] == 35.0 and plan["characters"] == ["Nell"]
    assert plan["location"] == "Lamp room" and plan["move"] == "static"
    assert "Z is up" in blocking.SYSTEM and "metres" in blocking.SYSTEM and "960x540" in blocking.SYSTEM


def test_a_script_that_imports_socket_is_refused_before_it_runs(person, s):
    LLM.reply(blocking.FEATURE, data={"script": SNEAKY, "notes": ""})
    r = write_and_render(person, s)
    assert r.state == "refused" and SANDBOX.calls == []
    assert r.error.startswith("Refused before running: import of socket is not allowed")
    assert r.problems[0]["rule"] == "import" and r.reference_id is None


def test_a_timeout_fails_the_run_with_timed_out(person, s):
    SANDBOX.mode = "timed_out"
    r = write_and_render(person, s)
    assert r.state == "failed" and r.error == "timed out" and r.reference_id is None


def test_an_unreachable_sandbox_fails_the_run_and_says_so(person, s):
    SANDBOX.mode = "unavailable"
    r = write_and_render(person, s)
    assert r.state == "failed" and "cannot be reached" in r.error


def test_a_revision_is_v2_and_keeps_v1(person, s):
    v1 = write_and_render(person, s)
    LLM.reply(blocking.FEATURE, data={"script": GOOD.replace("(0, -4, 1.6)", "(1, -3, 1.2)"), "notes": "lower"})
    v2 = write_and_render(person, s, parent_run_id=str(v1.id), note="Lower the camera and move it closer")
    assert v2.n == 2 and v2.parent_run_id == v1.id and v2.note == "Lower the camera and move it closer"
    assert v2.state == "rendered" and v2.reference_id != v1.reference_id
    again = row(person, v1.id)
    assert again.script == GOOD and again.state == "rendered" and again.reference_id == v1.reference_id
    with tenant_session(person.company_id) as db:
        notes = sorted(r.note for r in db.scalars(select(ShotReference).where(
            ShotReference.shot_id == uuid.UUID(s.shot_id), ShotReference.role == "composition")))
    assert notes == ["Blocking v1", "Blocking v2"]


def test_a_revision_needs_a_note(person, s):
    v1 = write_and_render(person, s)
    r = person.client.post(f"/api/shots/{s.shot_id}/blocking", json={"parent_run_id": str(v1.id)})
    assert r.status_code == 422


def test_a_hand_edit_is_a_new_version_checked_before_it_runs(person, s):
    v1 = write_and_render(person, s)
    r = person.client.put(f"/api/blocking-runs/{v1.id}/script", json={"script": SNEAKY})
    assert r.status_code == 201, r.text
    bad = r.json()
    assert bad["n"] == 2 and bad["origin"] == "you" and bad["state"] == "refused"
    run = person.client.post(f"/api/blocking-runs/{bad['id']}/run")
    assert run.status_code == 409 and run.json()["error"] == "script_refused" and "socket" in run.json()["detail"]
    ok = person.client.put(f"/api/blocking-runs/{v1.id}/script", json={"script": GOOD + "# moved\n"}).json()
    assert ok["n"] == 3 and ok["state"] == "scripted"
    started = person.client.post(f"/api/blocking-runs/{ok['id']}/run")
    assert started.status_code == 202 and started.json()["state"] == "rendering"
    run_job("render", started.json()["job_id"])
    assert row(person, ok["id"]).state == "rendered" and row(person, v1.id).script == GOOD


def test_a_reviewer_cannot_ask_for_blocking_and_another_company_sees_nothing(person, other, s):
    reviewer = new_member(person, "reviewer", "Rita")
    assert reviewer.client.post(f"/api/shots/{s.shot_id}/blocking", json={}).status_code == 403
    v1 = write_and_render(person, s)
    assert other.client.get(f"/api/blocking-runs/{v1.id}").status_code == 404
    assert other.client.get(f"/api/shots/{s.shot_id}/blocking").status_code == 404


def test_a_client_sees_the_render_but_not_the_script(person, s):
    from peoplehelpers import uid
    v1 = write_and_render(person, s)
    client = new_member(person, "client", "Cora")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code in (200, 201)
    assert client.client.get(f"/api/blocking-runs/{v1.id}").status_code == 404   # shot not shared yet
    r = person.client.post(f"/api/projects/{s.project_id}/shares",
                           json={"user_id": uid(client), "items": [{"item_type": "shot", "item_id": s.shot_id}]})
    assert r.status_code in (200, 201), r.text
    got = client.client.get(f"/api/blocking-runs/{v1.id}").json()
    assert got["state"] == "rendered" and got["reference_id"] == str(v1.reference_id)
    assert got["script"] == "" and got["notes"] == "" and got["output_media_ids"]
    [listed] = client.client.get(f"/api/shots/{s.shot_id}/blocking").json()
    assert listed["script"] == ""
    assert person.client.get(f"/api/blocking-runs/{v1.id}").json()["script"] == GOOD
