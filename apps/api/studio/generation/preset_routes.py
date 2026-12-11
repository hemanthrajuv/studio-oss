# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /presets: the chip groups from installed packs, each chip with its text, why, sources and pack version.

Any workspace member may read the list. With `shot_id`, the chips matching that shot's plan come back
preselected (projects.view on the shot's project, 404 when the shot is not visible).
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from studio.deps import AuthDep, DBDep
from studio.generation import presets

router = APIRouter(tags=["presets"])

NO_PRESETS = "No presets are installed. Generation still works; add a pack with presets to get chips."


class ChipOut(BaseModel):
    key: str
    pack_id: str
    pack_version: str
    entry_id: str
    group: str
    label: str
    phrase: str
    why: str
    sources: list[dict[str, Any]]
    match: dict[str, list[Any]]


class GroupOut(BaseModel):
    group: str
    label: str
    multi: bool
    chips: list[ChipOut]


class PresetsOut(BaseModel):
    groups: list[GroupOut]
    preselected: list[str]
    empty_message: str | None
    warnings: list[str]


def chip_out(c: presets.Chip) -> ChipOut:
    return ChipOut(key=c.key, pack_id=c.pack_id, pack_version=c.pack_version, entry_id=c.entry_id,
                   group=c.group, label=c.label, phrase=c.phrase, why=c.why, sources=c.sources, match=c.match)


@router.get("/presets")
def list_presets(auth: AuthDep, db: DBDep, shot_id: uuid.UUID | None = None) -> PresetsOut:
    chips = presets.installed(db)
    picked: list[str] = []
    if shot_id is not None:
        from studio.preproduction.shots import load_shot
        auth.permission = "projects.view"
        shot = load_shot(db, auth, shot_id)
        picked = [c.key for c in presets.preselect(presets.shot_plan(shot), chips)]
    groups = [GroupOut(group=g, label=presets.GROUP_LABELS[g], multi=g in presets.MULTI_GROUPS,
                       chips=[chip_out(c) for c in chips if c.group == g])
              for g in presets.GROUPS]
    groups = [g for g in groups if g.chips]
    return PresetsOut(groups=groups, preselected=picked, empty_message=None if chips else NO_PRESETS,
                      warnings=presets.last_warnings())
