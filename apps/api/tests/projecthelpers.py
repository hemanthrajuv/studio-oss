# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for projects-and-board tests: activity counts and quick stage lookups."""
from sqlalchemy import text

from studio.db import owner_engine


def activity_rows(project_id: str) -> list[dict]:
    with owner_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(
            text("select * from activity where project_id = :p order by at, id"), {"p": project_id})]


def stages(person, project_id: str) -> list[dict]:
    r = person.client.get(f"/api/projects/{project_id}/stages")
    assert r.status_code == 200, r.text
    return r.json()


def stage(person, project_id: str, kind: str) -> dict:
    return next(s for s in stages(person, project_id) if s["kind"] == kind)
