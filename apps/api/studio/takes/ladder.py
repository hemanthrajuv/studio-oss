# SPDX-License-Identifier: AGPL-3.0-or-later
"""The salvage menu: which fixes a take is offered, in which order, at what cost (salvage spec, "Salvage menu
in ladder order").

The order comes from an installed pack entry of kind `salvage_ladder` (`steps: [{op, why}]`) when one
exists, else the built-in order retrim, punch-in, flip, insert, re-seed, re-roll. Packs are read with the
same minimal approach as preset chips (learning-loop's validator over the packs root) until learning-loop's
loader takes over. Ops a pack leaves out follow its steps in built-in order, so every option is offered.
"""
from __future__ import annotations

import dataclasses
import logging
import pathlib
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from studio.packs.schema import SALVAGE_OPS, SalvageLadder
from studio.packs.validator import pack_dirs, validate_pack

log = logging.getLogger("studio.takes.ladder")

DEFAULT_ORDER: tuple[str, ...] = SALVAGE_OPS
FREE_OPS = frozenset({"retrim", "punch_in", "flip"})
PAID_OPS = frozenset({"reseed", "reroll"})

LABELS = {"retrim": "Retrim", "punch_in": "Punch-in", "flip": "Flip", "insert": "Insert shot",
          "reseed": "Re-seed from a good frame", "reroll": "Re-roll"}
BUILTIN_WHY = {
    "retrim": "Keep the good seconds; cutting costs nothing and changes nothing else.",
    "punch_in": "Crop in to hide a fault at the edge of frame; free, but check the delivery resolution.",
    "flip": "Mirror the take when only its direction is wrong; blocked where it breaks continuity.",
    "insert": "Cover a few bad seconds with a new short shot (hands, a prop, a reaction).",
    "reseed": "Start a new pair from the last good frame, so the good part is kept.",
    "reroll": "Generate a new pair from the same keyframe; the most expensive option.",
}


@dataclasses.dataclass(frozen=True)
class Rung:
    op: str
    label: str
    why: str
    free: bool
    cost: dict[str, Any]
    blocked: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class LadderSource:
    """Where the order came from: the built-in default or one pack entry (named in the menu)."""
    kind: str                      # builtin | pack
    pack: str | None = None
    pack_version: str | None = None
    entry_id: str | None = None
    title: str | None = None
    sources: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    steps: tuple[tuple[str, str], ...] = ()   # (op, why) as the pack lists them

    @property
    def label(self) -> str:
        if self.kind == "builtin":
            return "Built-in order"
        return f"{self.title} ({self.pack} {self.pack_version})"

    def as_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d.pop("steps")
        d["label"] = self.label
        return d


BUILTIN = LadderSource(kind="builtin")


@dataclasses.dataclass(frozen=True)
class Ladder:
    rungs: list[Rung]
    source: LadderSource
    warnings: list[str] = dataclasses.field(default_factory=list)

    @property
    def order(self) -> list[str]:
        return [r.op for r in self.rungs]

    def as_dict(self) -> dict[str, Any]:
        return {"rungs": [r.as_dict() for r in self.rungs], "source": self.source.as_dict(),
                "warnings": list(self.warnings)}


def installed_source(root: pathlib.Path | str | None = None) -> tuple[LadderSource, list[str]]:
    """The first valid `salvage_ladder` entry under the packs root (packs in folder order), or the
    built-in source. Later ladders are reported in the warnings, not merged."""
    from studio.generation.presets import packs_root
    root = pathlib.Path(root or packs_root())
    warnings: list[str] = []
    try:
        dirs = pack_dirs(root)
    except FileNotFoundError:
        return BUILTIN, warnings
    found: list[LadderSource] = []
    for d in dirs:
        report = validate_pack(d)
        if report.manifest is None:
            continue
        for issue in report.issues:
            if issue.file and _mentions_ladder(report.path / issue.file):
                warnings.append(f"skipped salvage ladder: {issue}")
        for le in report.entries:
            e = le.entry
            if isinstance(e, SalvageLadder):
                found.append(LadderSource(
                    kind="pack", pack=report.manifest.name, pack_version=report.manifest.version,
                    entry_id=e.id, title=e.title,
                    sources=[s.model_dump(mode="json", exclude_none=True) for s in e.sources],
                    steps=tuple((s.op, s.why.strip()) for s in e.steps)))
    for extra in found[1:]:
        warnings.append(f"{extra.pack}/{extra.entry_id}: another salvage ladder is installed "
                        f"({found[0].pack}/{found[0].entry_id}); the first is used")
    for w in warnings:
        log.warning("salvage ladder: %s", w)
    return (found[0] if found else BUILTIN), warnings


def _mentions_ladder(path: pathlib.Path) -> bool:
    try:
        return "salvage_ladder" in path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def _cost(op: str, costs: Mapping[str, Decimal | str | None]) -> dict[str, Any]:
    if op in FREE_OPS:
        return {"kind": "free", "usd": "0", "label": "Free"}
    if op == "insert":
        return {"kind": "new_shot", "usd": None,
                "label": "New shot: its keyframe and takes are quoted when you generate them"}
    usd = costs.get(op)
    return {"kind": "quote", "usd": None if usd is None else str(usd),
            "label": "Quoted before it runs" if usd is None else f"About ${Decimal(str(usd)):.2f}, quoted before it runs"}


def build(source: LadderSource = BUILTIN, costs: Mapping[str, Decimal | str | None] | None = None,
          blocks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
          warnings: Sequence[str] = ()) -> Ladder:
    """The menu in `source`'s order with each option's cost and any blocks (for example flip's
    continuity rules) attached."""
    costs, blocks = costs or {}, blocks or {}
    listed = list(source.steps)
    why = dict(listed)
    order = [op for op, _ in listed] + [op for op in DEFAULT_ORDER if op not in why]
    rungs = [Rung(op=op, label=LABELS[op], why=why.get(op) or BUILTIN_WHY[op], free=op in FREE_OPS,
                  cost=_cost(op, costs), blocked=[dict(b) for b in blocks.get(op, ())])
             for op in order]
    return Ladder(rungs=rungs, source=source, warnings=list(warnings))


def ladder(root: pathlib.Path | str | None = None, costs: Mapping[str, Decimal | str | None] | None = None,
           blocks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> Ladder:
    source, warnings = installed_source(root)
    return build(source, costs, blocks, warnings)
