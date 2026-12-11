# SPDX-License-Identifier: AGPL-3.0-or-later
"""Preset chips: tested prompt text from installed packs, grouped size, angle, lens, move and light.

A minimal loader (design: "Preset chips"). It reads every pack under the packs root with learning-loop's
validator (`studio.packs.validate_pack`, so there is one parser for the format) and keeps the valid
entries of kind `preset`. Unlike the craft-index loader, an invalid entry does not sink its pack here: the
entry is skipped with a load warning and the rest of the pack loads (preset-chips spec, "Invalid entry").
`sync()` rebuilds the global `preset_entries` table at start-up with the owner role; when learning-loop's
pack loader (its task 2.3) lands it becomes the only writer of that table and `sync()` here goes away.

Selection rule: one chip per group, except light, where several can be on at once. Preselection matches
a shot's planned size, angle, lens and move against each chip's `match` rules.
"""
from __future__ import annotations

import dataclasses
import logging
import os
import pathlib
import re
import threading
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any

from studio.config import REPO_ROOT
from studio.packs.schema import PRESET_GROUPS, Preset
from studio.packs.validator import pack_dirs, validate_pack

log = logging.getLogger("studio.presets")

GROUPS: tuple[str, ...] = PRESET_GROUPS          # size, angle, lens, move, light: also the prompt order
MULTI_GROUPS: frozenset[str] = frozenset({"light"})
GROUP_LABELS = {"size": "Size", "angle": "Angle", "lens": "Lens", "move": "Move", "light": "Light"}
# shot plan field each group preselects from (light is not planned as a chip on the shot list)
SHOT_FIELDS = {"size": "size", "angle": "angle", "lens": "lens_mm", "move": "move"}


@dataclasses.dataclass(frozen=True)
class Chip:
    pack_id: str
    pack_version: str
    entry_id: str
    group: str
    label: str
    phrase: str
    why: str
    sources: list[dict[str, Any]]
    match: dict[str, list[Any]]
    position: int = 0

    @property
    def key(self) -> str:
        """Stable id across the API: `<pack>/<entry>`."""
        return f"{self.pack_id}/{self.entry_id}"

    def row(self) -> dict[str, Any]:
        return {"pack_id": self.pack_id, "pack_version": self.pack_version, "entry_id": self.entry_id,
                "group": self.group, "label": self.label, "phrase": self.phrase, "why": self.why,
                "sources": self.sources, "match": self.match, "position": self.position}

    @classmethod
    def from_row(cls, r: Any) -> Chip:
        return cls(pack_id=r.pack_id, pack_version=r.pack_version, entry_id=r.entry_id, group=r.group,
                   label=r.label, phrase=r.phrase, why=r.why or "", sources=list(r.sources or []),
                   match=dict(r.match or {}), position=r.position or 0)


@dataclasses.dataclass
class LoadResult:
    chips: list[Chip]
    warnings: list[str]


def packs_root() -> pathlib.Path:
    return pathlib.Path(os.environ.get("STUDIO_PACKS_ROOT") or REPO_ROOT / "packs")


def load(root: pathlib.Path | None = None) -> LoadResult:
    """Every valid preset entry under `root` (a packs folder or one pack), plus a warning per problem."""
    root = pathlib.Path(root or packs_root())
    chips: list[Chip] = []
    warnings: list[str] = []
    try:
        dirs = pack_dirs(root)
    except FileNotFoundError as e:
        return LoadResult([], [str(e)])
    for d in dirs:
        report = validate_pack(d)
        if report.manifest is None:
            # not a pack at all, or a manifest we cannot read: nothing from it can be trusted
            warnings.extend(f"skipped pack: {i}" for i in report.issues)
            continue
        presets = [le for le in report.entries if isinstance(le.entry, Preset)]
        # issues only matter here when they touch preset files; a broken rubric elsewhere is not ours
        preset_files = {le.file for le in presets} | _files_declaring_presets(report)
        for issue in report.issues:
            if issue.file is None or issue.file in preset_files or issue.file == "pack.yaml":
                warnings.append(f"skipped entry: {issue}" if issue.entry else str(issue))
        for n, le in enumerate(presets):
            p: Preset = le.entry  # type: ignore[assignment]
            chips.append(Chip(
                pack_id=report.manifest.name, pack_version=report.manifest.version, entry_id=p.id,
                group=p.group, label=p.label, phrase=p.phrase.strip(), why=p.why.strip(),
                sources=[s.model_dump(mode="json", exclude_none=True) for s in p.sources],
                match={k: list(v) for k, v in p.match.items()}, position=n))
    seen: set[str] = set()
    unique = []
    for c in chips:
        if c.key in seen:
            warnings.append(f"{c.pack_id}: entry {c.entry_id!r} appears twice; the first is kept")
            continue
        seen.add(c.key)
        unique.append(c)
    for w in warnings:
        log.warning("preset load: %s", w)
    return LoadResult(unique, warnings)


def _files_declaring_presets(report: Any) -> set[str]:
    """Entry files that mention `kind: preset`, so an invalid preset's file still counts as a preset file
    even though no valid entry came out of it."""
    out = set()
    for issue in report.issues:
        if issue.file and issue.file != "pack.yaml":
            try:
                if re.search(r"kind:\s*preset\b", (report.path / issue.file).read_text("utf-8")):
                    out.add(issue.file)
            except (OSError, UnicodeDecodeError):
                out.add(issue.file)
    return out


# --- the global table ------------------------------------------------------------------------------

_state_lock = threading.Lock()
_last: LoadResult | None = None


def last_warnings() -> list[str]:
    return list(_last.warnings) if _last else []


def sync(root: pathlib.Path | None = None) -> LoadResult:
    """Rebuild `preset_entries` from the packs folder (owner role; the app role only reads it). Never raises:
    a database that is not migrated yet is logged and skipped, and the load warnings are kept for /presets."""
    global _last
    from sqlalchemy import delete, insert, text

    from studio.db import owner_engine
    from studio.generation.models import PresetEntry
    result = load(root)
    with _state_lock:
        _last = result
        try:
            with owner_engine().begin() as c:
                if c.execute(text("select to_regclass('public.preset_entries')")).scalar() is None:
                    return result
                c.execute(delete(PresetEntry))
                if result.chips:
                    c.execute(insert(PresetEntry), [ch.row() for ch in result.chips])
        except Exception as e:  # noqa: BLE001 - start-up must survive a missing database
            log.warning("preset entries not rebuilt: %s", str(e).splitlines()[0][:300])
    return result


def installed(db: Any) -> list[Chip]:
    """The chips in `preset_entries`, in group order, then pack, then file order."""
    from sqlalchemy import select

    from studio.generation.models import PresetEntry
    rows = [Chip.from_row(r) for r in db.scalars(select(PresetEntry))]
    return order(rows)


def order(chips: Iterable[Chip]) -> list[Chip]:
    rank = {g: i for i, g in enumerate(GROUPS)}
    return sorted(chips, key=lambda c: (rank.get(c.group, len(GROUPS)), c.pack_id, c.position, c.entry_id))


# --- selection and preselection --------------------------------------------------------------------

def choose(selected: Sequence[Chip], chip: Chip) -> list[Chip]:
    """Turn `chip` on. In a single-choice group it replaces whatever was on in that group; light adds."""
    if any(c.key == chip.key for c in selected):
        return list(selected)
    if chip.group in MULTI_GROUPS:
        return [*selected, chip]
    return [c for c in selected if c.group != chip.group] + [chip]


def normalise(chips: Sequence[Chip]) -> list[Chip]:
    """Apply the selection rule to a list sent by a client: the last chip named in a single group wins."""
    out: list[Chip] = []
    for c in chips:
        out = choose(out, c)
    return order(out)


def _norm(v: Any) -> str:
    return re.sub(r"[^a-z0-9.]+", "", str(v).lower())


def _matches(planned: Any, allowed: Iterable[Any]) -> bool:
    if planned is None or planned == "":
        return False
    for a in allowed:
        if isinstance(a, bool) or isinstance(planned, bool):
            if a is planned:
                return True
            continue
        if isinstance(a, (int, float, Decimal)):
            try:
                if Decimal(str(planned)) == Decimal(str(a)):
                    return True
            except ArithmeticError:
                pass
            continue
        if _norm(a) == _norm(planned):
            return True
    return False


def preselect(plan: dict[str, Any], chips: Sequence[Chip]) -> list[Chip]:
    """The chips that match a shot's plan: at most one per planned group, the first match in order."""
    picked: list[Chip] = []
    for group, field in SHOT_FIELDS.items():
        planned = plan.get(field)
        for c in order(chips):
            if c.group == group and _matches(planned, c.match.get(field, [])):
                picked.append(c)
                break
    return picked


def shot_plan(shot: Any) -> dict[str, Any]:
    return {f: getattr(shot, f, None) for f in SHOT_FIELDS.values()}
