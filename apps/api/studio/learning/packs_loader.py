# SPDX-License-Identifier: AGPL-3.0-or-later
"""The pack loader: packs folder -> craft index (`pack_entries`, `packs_installed`) and preset chips
(`preset_entries`), rebuilt from the files in one owner transaction.

    report = load()          # at API start, on POST /packs/reload, and in dev when the files change

Each pack is validated as a whole; an invalid pack installs nothing and is listed with its error (the
packs list and /health name it) while the other packs load. The index is never edited by hand: removing a
pack's folder and reloading removes its entries. Pack text is data for search and display only; nothing
from a pack is executed. Prompts and rubrics reach companies through the library file, not from here.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import logging
import pathlib
import threading
from typing import Any

from studio.packs.index import build_from
from studio.packs.schema import Preset
from studio.packs.validator import PackReport, pack_dirs, validate_pack

log = logging.getLogger(__name__)
LOCK_KEY = 0x5EED_9AC5  # advisory lock: one rebuild at a time across API processes


@dataclasses.dataclass
class LoadReport:
    packs: list[dict[str, Any]]
    entries: int
    presets: int
    digest: str
    loaded_at: dt.datetime
    error: str | None = None  # the rebuild itself failed (e.g. database not migrated)

    @property
    def invalid(self) -> list[dict[str, Any]]:
        return [p for p in self.packs if p["status"] != "ok"]

    def health(self) -> dict[str, str]:
        """pack name -> 'ok' or 'invalid', for the unauthenticated /health. Error text (paths, validator
        messages) stays in the log and in the signed-in GET /packs."""
        out = {p["name"]: "ok" if p["status"] == "ok" else "invalid" for p in self.packs}
        if self.error:
            out["(loader)"] = "failed"
        return out


_lock = threading.Lock()
_last: LoadReport | None = None


def last() -> LoadReport | None:
    return _last


def packs_root() -> pathlib.Path:
    from studio.generation.presets import packs_root as root
    return root()


def _reports(root: pathlib.Path) -> list[PackReport]:
    try:
        dirs = pack_dirs(root)
    except FileNotFoundError:
        return []
    reports = [validate_pack(d) for d in dirs]
    seen: dict[str, PackReport] = {}
    for r in reports:  # two folders claiming one pack name: the second is refused
        if r.manifest is None:
            continue
        first = seen.setdefault(r.manifest.name, r)
        if first is not r:
            from studio.packs.validator import Issue
            r.issues.append(Issue(r.name, "pack.yaml", None,
                                  f"pack name {r.manifest.name!r} is already used by folder {first.path.name}"))
    return reports


def digest_of(reports: list[PackReport]) -> str:
    h = hashlib.sha256()
    for r in sorted(reports, key=lambda r: str(r.path)):
        h.update(f"{r.path.name}\0{r.digest}\0".encode())
    return h.hexdigest()


def current_digest(root: pathlib.Path | None = None) -> str:
    root = pathlib.Path(root or packs_root())
    try:
        return digest_of([validate_pack(d) for d in pack_dirs(root)])
    except FileNotFoundError:
        return digest_of([])


def preset_rows(reports: list[PackReport]) -> list[dict[str, Any]]:
    """generation-core's `preset_entries` rows from the valid packs' preset entries."""
    from studio.generation.presets import Chip
    rows, seen = [], set()
    for r in reports:
        if not r.ok:
            continue
        for n, le in enumerate(x for x in r.entries if isinstance(x.entry, Preset)):
            p: Preset = le.entry  # type: ignore[assignment]
            chip = Chip(pack_id=r.manifest.name, pack_version=r.manifest.version, entry_id=p.id, group=p.group,
                        label=p.label, phrase=p.phrase.strip(), why=p.why.strip(),
                        sources=[s.model_dump(mode="json", exclude_none=True) for s in p.sources],
                        match={k: list(v) for k, v in p.match.items()}, position=n)
            if chip.key not in seen:
                seen.add(chip.key)
                rows.append(chip)
    return rows


def load(root: pathlib.Path | None = None, *, enqueue_sync: bool = True) -> LoadReport:
    """Validate every pack under `root` and rebuild the index and preset chips. Never raises: a failure to
    write is kept on the report (and in /health) and the previous index stays in place."""
    global _last
    from sqlalchemy import delete, insert, text

    from studio.db import owner_engine
    from studio.generation import presets
    from studio.generation.models import PresetEntry
    from studio.learning.models import PackEntry, PackInstalled

    root = pathlib.Path(root or packs_root())
    reports = _reports(root)
    idx = build_from(reports)
    chips = preset_rows(reports)
    now = dt.datetime.now(dt.timezone.utc)
    report = LoadReport(packs=idx.packs, entries=len(idx.entries), presets=len(chips), digest=digest_of(reports),
                        loaded_at=now)
    with _lock:
        try:
            with owner_engine().begin() as c:
                c.execute(text("select pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
                c.execute(delete(PackEntry))
                c.execute(delete(PackInstalled))
                if idx.packs:
                    c.execute(insert(PackInstalled), [{**p, "loaded_at": now} for p in idx.packs])
                if idx.entries:
                    c.execute(insert(PackEntry), [{k: e[k] for k in (
                        "pack", "pack_version", "entry_id", "kind", "title", "body", "sources", "licence",
                        "search_text", "file", "file_sha256")} for e in idx.entries])
                c.execute(delete(PresetEntry))
                if chips:
                    c.execute(insert(PresetEntry), [ch.row() for ch in chips])
        except Exception as e:  # noqa: BLE001 - start-up must survive a database that is not ready
            report.error = str(e).splitlines()[0][:300]
            log.warning("packs not loaded: %s", report.error)
        _last = report
        with presets._state_lock:  # /presets shows the skipped packs as warnings
            presets._last = presets.LoadResult(chips, [f"skipped pack {p['name']}: {p['error']}"
                                                       for p in report.invalid])
    for p in report.invalid:
        log.warning("pack %s skipped: %s", p["name"], p["error"])
    if enqueue_sync and not report.error:
        _after_load()
    return report


def _after_load() -> None:
    """Hook for packs.sync (learning-loop 4.2): companies pick up new library versions after a reload."""
    try:
        from studio.learning import sync
    except ImportError:
        return
    sync.after_pack_load()


def reload_if_changed(root: pathlib.Path | None = None) -> LoadReport | None:
    """Dev only: reload when the files' digest differs from the last load's."""
    from studio.config import get_settings
    if get_settings().env != "dev":
        return None
    if _last is not None and _last.digest == current_digest(root):
        return None
    return load(root)
