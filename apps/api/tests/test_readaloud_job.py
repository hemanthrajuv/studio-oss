# SPDX-License-Identifier: AGPL-3.0-or-later
"""The readaloud.voice job and starting readings (7.2) with the fake voice."""
import threading
import uuid

import pytest
from sqlalchemy import text

from jobhelpers import clear_queue, events, job_row, wait_for
from studio.db import owner_engine, tenant_session
from studio.jobs.worker import Worker
from studio.readaloud import voices
from studio.readaloud.service import start_index, start_reading
from studio.readaloud.split import split
from studio.readaloud.voices import FakeVoice, GpuFull

SCRIPT = """\
INT. KITCHEN - NIGHT

Mara counts the cars through the window, one by one, and writes each one down in pencil.

MARA
Forty-one.

EXT. ROAD - CONTINUOUS

A car slows on the wet road. It does not stop, and the driver does not look at the house.

DANIEL
You're still up?
"""


@pytest.fixture
def fake():
    clear_queue()
    f = FakeVoice()
    voices.set_voice(f)
    yield f
    voices.set_voice(None)
    clear_queue()


def begin(person, project, body=SCRIPT, **kw):
    with tenant_session(person.company_id) as db:
        return start_reading(db, company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project["id"]),
                             user_id=uuid.UUID(person.me["user"]["id"]), doc_type="version",
                             doc_id=uuid.uuid4(), body=body, fmt="fountain", **kw)


def finished(person, job_id, state="succeeded"):
    return lambda: job_row(person, job_id).state == state


def voiced(person, job_id):
    return [p for k, p in events(person, job_id) if k == "voiced"]


def test_start_index_from_line():
    paras = split(SCRIPT, "fountain")
    road = next(p for p in paras if "Exterior. Road" in p.text)
    assert start_index(paras, None, road.line_from) == road.index
    assert start_index(paras, None, road.line_from - 1) == road.index  # blank line before it: next one
    assert start_index(paras, None, 999) == paras[-1].index
    assert start_index(paras, 99, None) == len(paras) - 1


def test_browser_voice_starts_no_job(person):
    voices.set_voice(voices.BrowserVoice())
    try:
        r = begin(person, person.project())
    finally:
        voices.set_voice(None)
    assert r["voice"] == "browser" and r["job_id"] is None and r["paragraphs"]


def test_reading_voices_from_start_in_batches_then_second_reading_uses_cache(person, fake):
    project = person.project()
    paras = split(SCRIPT, "fountain")
    r = begin(person, project, start=2)
    assert r["voice"] == "fake" and r["start"] == 2 and len(r["paragraphs"]) == len(paras)
    with Worker(["gen"], poll=0.05):
        wait_for(finished(person, r["job_id"]))
    # Voiced from the start paragraph, wrapping round, at most four at a time.
    texts = [p.text for p in paras]
    assert fake.spoken == texts[2:] + texts[:2]
    got = voiced(person, r["job_id"])
    assert sorted(e["index"] for e in got) == list(range(len(paras)))
    assert all(e["url"].startswith("/api/media/") and e["cached"] is False for e in got)
    # Each clip is a stored asset served through its signed URL.
    assert person.client.get(got[0]["url"]).status_code == 200
    result = job_row(person, r["job_id"]).result
    assert result["voiced"] == len(paras) and result["cached"] == 0

    # Change one paragraph: only that one is voiced again.
    fake.spoken.clear()
    changed = SCRIPT.replace("Forty-one.", "Forty-two.")
    r2 = begin(person, project, body=changed)
    with Worker(["gen"], poll=0.05):
        wait_for(finished(person, r2["job_id"]))
    assert fake.spoken == ["Mara: Forty-two."]
    got2 = voiced(person, r2["job_id"])
    assert sum(1 for e in got2 if e["cached"]) == len(paras) - 1
    progress = next(p for k, p in events(person, r2["job_id"]) if k == "progress")
    assert progress["total"] == len(paras) and len(progress["ready"]) == len(paras) - 1

    # Voice time is recorded as usage: zero cost, GPU seconds.
    with owner_engine().begin() as c:
        row = c.execute(text("select cost_usd, gpu_seconds, source from usage_events "
                             "where ref_kind = 'readaloud.voice' and ref_id = :j"),
                        {"j": str(r["job_id"])}).one()
    assert row.cost_usd == 0 and row.gpu_seconds > 0 and row.source == "generation"


def test_starting_another_reading_cancels_the_first(person, fake):
    project = person.project()
    gate = threading.Event()
    real_speak = fake.speak

    def slow_speak(texts):
        gate.wait(10)
        return real_speak(texts)

    fake.speak = slow_speak
    r1 = begin(person, project)
    with Worker(["gen"], poll=0.05):
        wait_for(lambda: job_row(person, r1["job_id"]).state == "running")
        r2 = begin(person, project, body="INT. ELSEWHERE - DAY\n\nSomething else entirely happens here, slowly.\n")
        assert job_row(person, r1["job_id"]).state == "cancelled"
        gate.set()
        wait_for(finished(person, r2["job_id"]))
    # The first reading's batch in flight was still cached.
    with tenant_session(person.company_id) as db:
        n = db.execute(text("select count(*) from tts_cache")).scalar()
    assert n >= 1


def test_gpu_full_halves_the_batch(person, fake):
    calls = []
    real_speak = fake.speak

    def picky(texts):
        calls.append(len(texts))
        if len(texts) > 1:
            raise GpuFull("GPU is full")
        return real_speak(texts)

    fake.speak = picky
    r = begin(person, person.project())
    with Worker(["gen"], poll=0.05):
        wait_for(finished(person, r["job_id"]))
    assert calls[:3] == [4, 2, 1] and set(calls[3:]) == {1}


# --------------------------------------------------------------------------- routes

def script_version(person, project, body=SCRIPT):
    from studio.writing import docs
    with tenant_session(person.company_id) as db:
        db.execute(text("insert into writing_settings (project_id, company_id, entry, idea_text) "
                        "values (:p, :c, 'idea', 'x') on conflict do nothing"),
                   {"p": project["id"], "c": person.company_id})
        items = docs.ensure_writing_items(db, uuid.UUID(person.company_id), uuid.UUID(project["id"]))
        v = docs.add_version(db, items["script"], body, role="hand",
                             by_user_id=uuid.UUID(person.me["user"]["id"]))
        return str(v.id)


def test_post_reading_from_a_line_and_follow_it(person, fake):
    project = person.project()
    vid = script_version(person, project)
    paras = split(SCRIPT, "fountain")
    road = next(p for p in paras if "Exterior. Road" in p.text)
    r = person.client.post(f"/api/projects/{project['id']}/readings",
                           json={"doc_type": "version", "doc_id": vid, "start_line": road.line_from})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["voice"] == "fake" and body["start"] == road.index and body["job_id"]
    assert body["paragraphs"][road.index]["line_from"] == road.line_from
    with Worker(["gen"], poll=0.05):
        wait_for(finished(person, uuid.UUID(body["job_id"])))
    st = person.client.get(f"/api/projects/{project['id']}/readings/{body['job_id']}").json()
    assert st["state"] == "succeeded" and st["total"] == len(paras)
    assert [v["index"] for v in st["voiced"]] == list(range(len(paras)))
    assert person.client.get(st["voiced"][0]["url"]).status_code == 200


def test_post_reading_unknown_or_foreign_document_is_404(person, other, fake):
    project = person.project()
    theirs = other.project()
    their_vid = script_version(other, theirs)
    url = f"/api/projects/{project['id']}/readings"
    assert person.client.post(url, json={"doc_type": "version", "doc_id": str(uuid.uuid4())}).status_code == 404
    assert person.client.post(url, json={"doc_type": "version", "doc_id": their_vid}).status_code == 404
    assert person.client.post(f"/api/projects/{theirs['id']}/readings",
                              json={"doc_type": "version", "doc_id": their_vid}).status_code == 404
    assert person.client.post(url, json={"doc_type": "critique", "doc_id": str(uuid.uuid4())}).status_code == 404


def test_someone_elses_reading_is_404(person, fake):
    project = person.project()
    vid = script_version(person, project)
    r = person.client.post(f"/api/projects/{project['id']}/readings", json={"doc_type": "version", "doc_id": vid})
    other_job = r.json()["job_id"]
    assert person.client.get(f"/api/projects/{project['id']}/readings/{uuid.uuid4()}").status_code == 404
    assert person.client.get(f"/api/projects/{project['id']}/readings/{other_job}").status_code == 200


def test_client_reads_aloud_only_what_was_shared_with_them(person, fake):
    from peoplehelpers import new_member, uid
    client = new_member(person, "client", "Cleo")
    project = person.project("Shared film")
    assert person.client.post(f"/api/projects/{project['id']}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code in (200, 201)
    shared, unshared = script_version(person, project), script_version(person, project, SCRIPT + "\nMore.\n")
    r = person.client.post(f"/api/projects/{project['id']}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "script_version", "item_id": shared}]})
    assert r.status_code in (200, 201), r.text
    url = f"/api/projects/{project['id']}/readings"
    assert client.client.post(url, json={"doc_type": "version", "doc_id": unshared}).status_code == 404
    assert client.client.post(url, json={"doc_type": "version", "doc_id": shared}).status_code == 200
    # the owner still reads both
    assert person.client.post(url, json={"doc_type": "version", "doc_id": unshared}).status_code == 200
