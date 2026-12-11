# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gate C (breakdown) for projects-and-board's registries: the requirement (an approved breakdown
version drawn from the script that is approved now), the snapshot a pass records ({breakdown, script}
approved versions), the stage's items, and its next steps."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.preproduction.breakdown import service
from studio.projects import registry
from studio.writing import docs
from studio.writing.models import WorkVersion


def stale_reason(db: DB, project) -> str | None:
    """Why the approved breakdown needs a look: it was drawn from a script version that is no longer
    the approved one. None when it is current (or nothing is approved)."""
    it = service.item(db, project.id)
    script_it = service.script_item(db, project.id)
    if it is None or it.approved_version_id is None or script_it is None or script_it.approved_version_id is None:
        return None
    v = db.get(WorkVersion, it.approved_version_id)
    seen = (v.based_on or {}).get(str(script_it.id))
    if seen is None or seen == str(script_it.approved_version_id):
        return None
    old = db.get(WorkVersion, uuid.UUID(seen))
    now = db.get(WorkVersion, script_it.approved_version_id)
    return f"Breakdown v{v.n} was drawn from script v{old.n if old else '?'}; script v{now.n} is approved now."


@registry.gate_requirement("breakdown")
def breakdown_requirement(db: DB, project) -> list[str]:
    it = service.item(db, project.id)
    if it is None or it.approved_version_id is None:
        return ["The breakdown has an approved version."]
    why = stale_reason(db, project)
    return [f"The breakdown needs a look: {why}"] if why else []


@registry.gate_snapshot("breakdown")
def breakdown_versions(db: DB, project) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in (service.item(db, project.id), service.script_item(db, project.id)):
        if it is not None and it.approved_version_id is not None:
            out[f"{it.kind}:{it.id}"] = str(it.approved_version_id)
    return out


@registry.stage_items("breakdown")
def breakdown_items(db: DB, project) -> list[str]:
    it = service.item(db, project.id)
    if it is None:
        return []
    n = db.scalar(select(func.count()).select_from(WorkVersion).where(WorkVersion.item_id == it.id)) or 0
    return [f"{n} breakdown version{'s' if n != 1 else ''}"] if n else []


@registry.next_steps("breakdown")
def breakdown_steps(db: DB, project, principal) -> list[registry.Step]:
    base = f"/p/{project.id}"
    if service.approved_script(db, project.id) is None:
        return [registry.Step("Approve the script first", f"{base}/script")]
    it = service.item(db, project.id)
    latest = docs.latest(db, it.id) if it is not None else None
    if latest is None:
        return [registry.Step("Run the breakdown", f"{base}/breakdown")]
    if docs.needs_a_look_reason(db, it, latest):
        return [registry.Step("Run the breakdown again: the script changed", f"{base}/breakdown")]
    if it.approved_version_id != latest.id:
        return [registry.Step(f"Review breakdown v{latest.n}", f"{base}/breakdown?v={latest.id}")]
    return []
