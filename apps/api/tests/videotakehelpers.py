# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for video take, batch edit and region edit tests: a ready chosen keyframe on shot 12B, video
models set to the mock provider, the review gate turned off (or left on), takes with fixture clips, and
running gen / render jobs."""
from __future__ import annotations

import hashlib
import pathlib
import uuid

from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import media, picture
from jobhelpers import claim_until
from studio.db import owner_engine, tenant_session
from studio.db.models import Asset
from studio.generation.models import Keyframe
from studio.jobs.worker import Worker
from studio.media.store import get_store
from studio.preproduction.models import Shot
from studio.takes.models import Take, TakePair


def uid(person) -> uuid.UUID:
    return uuid.UUID(person.me["user"]["id"])


def set_step(person, step: str, model_id: str, params: dict | None = None) -> None:
    from studio.generation import model_settings
    with tenant_session(person.company_id) as db:
        model_settings.put(db, person.company_id, None, step, None, model_id, params or {}, uid(person))


def set_video_models(person, draft="mock:video", final="mock:video") -> None:
    set_step(person, "video_draft", draft)
    set_step(person, "video_final", final)


def gate(person, project_id: str, enabled: bool) -> None:
    """Turn review's keyframe-before-animate gate on or off for the project."""
    with owner_engine().begin() as c:
        c.execute(text("insert into review_gate_rules (company_id, project_id, gate, enabled) "
                       "values (:c, :p, 'keyframe_before_animate', :e) on conflict (company_id, project_id, gate) "
                       "do update set enabled = excluded.enabled"),
                  {"c": person.company_id, "p": project_id, "e": enabled})


def keyframe(person, project_id: str, shot_id: str, *, n: int = 1, seed: int = 101, choose: bool = True,
             tier: str = "draft") -> str:
    c, p = uuid.UUID(person.company_id), uuid.UUID(project_id)
    with tenant_session(person.company_id) as db:
        m = media(db, c, p, picture(seed), f"kf-{n}.png")
        k = Keyframe(company_id=c, project_id=p, shot_id=uuid.UUID(shot_id), n=n, tier=tier, state="ready",
                     media_id=m, prompt_typed="Nell lifts the lamp", prompt_sent="Nell lifts the lamp.",
                     prompt_parts=[], chips=[], references=[], lock_versions={}, model_id="mock:image",
                     provider_id="mock", seed=seed, settings={"width": 64, "height": 64})
        db.add(k)
        db.flush()
        if choose:
            db.get(Shot, uuid.UUID(shot_id)).chosen_keyframe_id = k.id
        return str(k.id)


def set_shot(person, shot_id: str, **fields) -> None:
    with tenant_session(person.company_id) as db:
        s = db.get(Shot, uuid.UUID(shot_id))
        for k, v in fields.items():
            setattr(s, k, v)


def clip_media(person, project_id: str, path: pathlib.Path, name: str = "take.mp4") -> str:
    data = path.read_bytes()
    c, p = uuid.UUID(person.company_id), uuid.UUID(project_id)
    with tenant_session(person.company_id) as db:
        aid = uuid.uuid4()
        key = f"{c}/{p}/{aid}"
        get_store().put(key, data, "video/mp4")
        db.add(Asset(id=aid, company_id=c, project_id=p, key=key, filename=name, content_type="video/mp4",
                     size=len(data), sha256=hashlib.sha256(data).hexdigest()))
        return str(aid)


def pair_with_clips(person, project_id: str, shot_id: str, keyframe_id: str, clips: list[pathlib.Path],
                    pair_type: str = "selects", seconds: float = 4.0, fps: int = 30) -> tuple[str, list[str]]:
    """A pair whose takes A and B are ready with the given fixture clips."""
    c, p, s = uuid.UUID(person.company_id), uuid.UUID(project_id), uuid.UUID(shot_id)
    media_ids = [clip_media(person, project_id, path, f"take-{slot}.mp4") for slot, path in zip("AB", clips)]
    with tenant_session(person.company_id) as db:
        pair = TakePair(company_id=c, project_id=p, shot_id=s, keyframe_id=uuid.UUID(keyframe_id),
                        pair_type=pair_type, tier="draft", state="ready")
        db.add(pair)
        db.flush()
        ids = []
        for slot, mid, seed in zip("AB", media_ids, (7, 8)):
            t = Take(company_id=c, project_id=p, shot_id=s, pair_id=pair.id, slot=slot, n=1, relation="pair",
                     keyframe_id=uuid.UUID(keyframe_id), media_id=uuid.UUID(mid), duration_s=seconds, fps=fps,
                     width=320, height=180, model_id="mock:video", provider_id="mock", seed=seed, state="ready",
                     motion_prompt_typed="Nell lifts the lamp", motion_prompt_sent="Nell lifts the lamp.")
            db.add(t)
            db.flush()
            ids.append(str(t.id))
        return str(pair.id), ids


def run_quote_jobs(person, qid) -> None:
    for job_id, _state, _ in jobs_of_quote(person, qid):
        Worker(["gen"]).run(claim_until("gen", job_id))


def run_render(job_id) -> None:
    Worker(["render"]).run(claim_until("render", uuid.UUID(str(job_id))))


def take(person, take_id) -> Take:
    with tenant_session(person.company_id) as db:
        t = db.get(Take, uuid.UUID(str(take_id)))
        db.expunge(t)
        return t


def media_sha(person, media_id) -> str:
    with tenant_session(person.company_id) as db:
        return db.get(Asset, uuid.UUID(str(media_id))).sha256


def stored_bytes(person, media_id) -> bytes:
    with tenant_session(person.company_id) as db:
        return get_store().get(db.get(Asset, uuid.UUID(str(media_id))).key)


def poll_racing_the_worker(person, job_id, store, poll) -> dict:
    """raweb's lost update, staged: the job is claimed (`running`) while its row is still `queued`; the worker
    runs `store(worker_db)` and holds the row lock without committing; meanwhile `poll(db)` (the API's read
    path) reads the job as running and its write waits on the lock. Asserts the poll really waited, then
    commits the worker. Returns what `poll` recorded."""
    import threading
    import time

    from jobhelpers import claim_until
    from studio.db import app_session, set_company

    claimed = claim_until("gen", uuid.UUID(str(job_id)))
    worker = app_session()
    wtx = worker.begin()
    set_company(worker, person.company_id)
    store(worker)
    done, seen = threading.Event(), {}

    def run_poll():
        with tenant_session(person.company_id) as db:
            seen.update(poll(db) or {})
        done.set()

    t = threading.Thread(target=run_poll)
    t.start()
    time.sleep(0.8)
    waited = not done.is_set()
    wtx.commit()
    worker.close()
    t.join(10)
    assert waited, "the poll should wait on the worker's row lock"
    assert done.is_set()
    del claimed
    return seen
