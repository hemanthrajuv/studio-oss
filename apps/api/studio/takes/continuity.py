# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules that block flip because mirroring the take would break continuity (salvage spec, "Flip blocked
where it breaks continuity").

`flip_blocks()` is pure: it takes the shot, the held locks of the characters in it and the shot's
neighbours, and returns every rule that blocks, each with a reason the person reads. An empty list means
flip may run. `gather()` collects those inputs from the database for one shot.

Rules:
- text: the shot is marked as showing text or lettering; it would read backwards.
- one_sided: a character in the shot has a held lock listing a one-sided feature (a scar on the left
  cheek, a parting on the right); it would switch sides.
- screen_direction: the shot runs left to right (or right to left) and a neighbour in film order within
  the same scene runs the same way; flipping reverses it against them. Neutral shots never block here.
"""
from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Sequence
from typing import Any

DIRECTIONS = ("ltr", "rtl")


@dataclasses.dataclass(frozen=True)
class ShotFacts:
    code: str
    has_text: bool = False
    screen_direction: str = "neutral"


@dataclasses.dataclass(frozen=True)
class LockFacts:
    character: str
    one_sided_features: Sequence[str] = ()
    lock_id: str | None = None
    lock_version: int | None = None


@dataclasses.dataclass(frozen=True)
class Block:
    rule: str
    reason: str
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "reason": self.reason, "detail": self.detail}


def _join(names: Sequence[str]) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def flip_blocks(shot: ShotFacts, locks: Sequence[LockFacts] = (),
                neighbours: Sequence[ShotFacts] = ()) -> list[Block]:
    """Every continuity rule that blocks flipping `shot`. `neighbours` are the active shots just before
    and just after it in film order within its scene (zero, one or two)."""
    out: list[Block] = []
    if shot.has_text:
        out.append(Block("text", "text would read backwards"))
    for lock in locks:
        feats = [f.strip() for f in lock.one_sided_features if f and f.strip()]
        if feats:
            out.append(Block("one_sided", f"{lock.character}'s {_join(feats)} would switch sides",
                             {"character": lock.character, "features": feats, "lock_id": lock.lock_id,
                              "lock_version": lock.lock_version}))
    if shot.screen_direction in DIRECTIONS:
        same = [n.code for n in neighbours if n.screen_direction == shot.screen_direction]
        if same:
            out.append(Block("screen_direction", f"breaks screen direction with {_join(same)}",
                             {"direction": shot.screen_direction, "neighbours": same}))
    return out


# --- database -------------------------------------------------------------------------------------

def neighbours_in_scene(ordered: Sequence[Any], shot_id: uuid.UUID) -> list[Any]:
    """The shots just before and after `shot_id` in `ordered` (film order) that share its scene."""
    idx = next((i for i, s in enumerate(ordered) if s.id == shot_id), None)
    if idx is None:
        return []
    me = ordered[idx]
    out = []
    for j in (idx - 1, idx + 1):
        if 0 <= j < len(ordered) and ordered[j].scene_element_id == me.scene_element_id:
            out.append(ordered[j])
    return out


def gather(db: Any, shot: Any) -> tuple[ShotFacts, list[LockFacts], list[ShotFacts]]:
    """The inputs of `flip_blocks` for a stored shot: held locks of the characters named in its action or
    keyframe prompt, and its neighbours in film order within the scene."""
    from sqlalchemy import literal_column, or_, select

    from studio.preproduction.complexity import people_named
    from studio.preproduction.models import CharacterLock, LibraryAsset, ProjectAsset
    from studio.preproduction.order import film_order

    def facts(s: Any) -> ShotFacts:
        return ShotFacts(code=s.code, has_text=bool(s.has_text), screen_direction=s.screen_direction or "neutral")

    ordered = film_order(db, shot.project_id)
    near = [facts(s) for s in neighbours_in_scene(ordered, shot.id)]
    in_project = select(ProjectAsset.asset_id).where(ProjectAsset.project_id == shot.project_id)
    rows = db.execute(
        # one_sided_features is added by takes-and-edits (0007_1); preproduction's mapping does not carry it
        select(CharacterLock, LibraryAsset.name, literal_column("character_locks.one_sided_features"))
        .join(LibraryAsset, LibraryAsset.id == CharacterLock.asset_id)
        .where(CharacterLock.state == "held", LibraryAsset.kind == "character",
               or_(LibraryAsset.project_id == shot.project_id, LibraryAsset.id.in_(in_project)))).all()
    by_name: dict[str, Any] = {}
    features: dict[Any, list[str]] = {}
    for lock, name, feats in rows:
        features[lock.id] = list(feats or [])
        if name and (name not in by_name or by_name[name].n < lock.n):
            by_name[name] = lock
    text = f"{shot.action or ''}\n{shot.keyframe_prompt or ''}"
    named = set(people_named(text, list(by_name)))
    locks = [LockFacts(character=n, one_sided_features=features[by_name[n].id],
                       lock_id=str(by_name[n].id), lock_version=by_name[n].n)
             for n in sorted(named)]
    return facts(shot), locks, near
