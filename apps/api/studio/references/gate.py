# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gate D (references): ready when no picture or researched fact waits for review and every character,
location and prop the project uses (states included) has at least one kept picture linked to it.

`references_status` is the one answer the gate requirement, the gate panel (`GET .../gates/references`),
the desk and the copilot read. The requirement returns one line per waiting count and per missing
asset, so the gate cannot pass, not even with "approve anyway", until it is ready.
"""
from __future__ import annotations

import dataclasses

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.preproduction.models import LibraryAsset
from studio.projects import registry
from studio.references import service
from studio.references.models import Reference, ReferenceLink
from studio.writing.models import StoryFact


@dataclasses.dataclass
class Status:
    pictures_to_review: int
    facts_to_review: int
    missing: list[dict]

    @property
    def to_review(self) -> int:
        return self.pictures_to_review + self.facts_to_review

    @property
    def ready(self) -> bool:
        return self.to_review == 0 and not self.missing

    def lines(self) -> list[str]:
        out = []
        if self.to_review:
            out.append(f"{self.to_review} finding{'s' if self.to_review != 1 else ''} to review")
        out += [f"{m['name']} has no kept picture" for m in self.missing]
        return out

    def as_dict(self) -> dict:
        return {"ready": self.ready, "pictures_to_review": self.pictures_to_review,
                "facts_to_review": self.facts_to_review, "to_review": self.to_review,
                "missing": self.missing, "lines": self.lines()}


def references_status(db: DB, project) -> Status:
    pictures = db.scalar(select(func.count()).select_from(Reference).where(
        Reference.project_id == project.id, Reference.status == "proposed")) or 0
    facts = db.scalar(select(func.count()).select_from(StoryFact).where(
        StoryFact.project_id == project.id, StoryFact.status == "proposed",
        StoryFact.origin_type == "research")) or 0
    ids = service.project_asset_ids(db, project.id)
    assets = list(db.scalars(select(LibraryAsset).where(
        LibraryAsset.id.in_(ids), LibraryAsset.kind.in_(service.KINDS), LibraryAsset.archived_at.is_(None))
        .order_by(LibraryAsset.kind, LibraryAsset.name))) if ids else []
    kept = set(db.scalars(select(ReferenceLink.target_id).join(Reference, Reference.id == ReferenceLink.reference_id)
                          .where(ReferenceLink.target_kind == "asset", Reference.status == "kept",
                                 Reference.project_id == project.id)))
    order = {k: i for i, k in enumerate(service.KINDS)}
    missing = [{"asset_id": str(a.id), "kind": a.kind, "name": service.asset_title(a)}
               for a in sorted(assets, key=lambda a: (order[a.kind], a.name.lower(), a.state or ""))
               if a.id not in kept]
    return Status(pictures, facts, missing)


@registry.gate_requirement("references")
def references_requirement(db: DB, project) -> list[str]:
    return references_status(db, project).lines()


@registry.next_steps("references")
def references_steps(db: DB, project, principal) -> list[registry.Step]:
    s = references_status(db, project)
    base = f"/p/{project.id}/references"
    steps = []
    if s.to_review:
        steps.append(registry.Step(f"Review {s.to_review} finding{'s' if s.to_review != 1 else ''}", base))
    for m in s.missing[:3]:
        steps.append(registry.Step(f"Add a picture of {m['name']}", f"{base}?asset={m['asset_id']}"))
    return steps


@registry.stage_items("references")
def references_items(db: DB, project) -> list[str]:
    n = db.scalar(select(func.count()).select_from(Reference).where(
        Reference.project_id == project.id, Reference.status == "kept")) or 0
    return [f"{n} kept picture{'s' if n != 1 else ''}"] if n else []
