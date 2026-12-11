# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shots and finished keyframe versions written straight to the database, for review tests."""
import uuid

from genshothelpers import media, picture
from studio.db import tenant_session
from studio.generation.models import Keyframe
from studio.preproduction.models import Shot

CHIP = {"key": "house/low-angle", "pack_id": "house", "pack_version": "1", "entry_id": "low-angle",
        "group": "camera", "label": "Low angle", "phrase": "low angle, lens at waist height"}


def shot(person, project_id: str, code: str = "12B") -> str:
    with tenant_session(person.company_id) as db:
        s = Shot(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id), code=code,
                 keyframe_prompt=f"Shot {code}")
        db.add(s)
        db.flush()
        return str(s.id)


def keyframe(person, project_id: str, shot_id: str | None, *, n: int = 1, seed: int = 101,
             prompt: str = "Nell lifts the safety lamp", chips=None, settings=None, model: str = "mock:image",
             state: str = "ready", parent_id: str | None = None) -> str:
    c, p = uuid.UUID(person.company_id), uuid.UUID(project_id)
    with tenant_session(person.company_id) as db:
        m = media(db, c, p, picture(seed), f"kf-{n}.png")
        k = Keyframe(company_id=c, project_id=p, shot_id=uuid.UUID(shot_id) if shot_id else None, n=n,
                     state=state, media_id=m, prompt_typed=prompt, prompt_sent=prompt + ", cinematic still",
                     prompt_parts=[{"text": prompt, "source": "shot"}], chips=[CHIP] if chips is None else chips,
                     references=[], lock_versions={}, model_id=model, provider_id="mock", seed=seed,
                     settings=settings or {"width": 1024}, parent_id=uuid.UUID(parent_id) if parent_id else None)
        db.add(k)
        db.flush()
        return str(k.id)


def scene(person, title: str = "Lighthouse") -> tuple[str, str, str]:
    """(project, shot 12B, one finished keyframe)."""
    pid = person.project(title)["id"]
    sid = shot(person, pid)
    return pid, sid, keyframe(person, pid, sid)
