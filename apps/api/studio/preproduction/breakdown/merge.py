# SPDX-License-Identifier: AGPL-3.0-or-later
"""Breakdown elements: flatten a model breakdown into stable elements, merge a re-run onto the elements
a project already has (overrides, additions and removals survive), and rebuild the self-contained
snapshot every breakdown version stores.

An element is keyed by (kind, key): scenes and beats by their id, cast, locations and props by a
normalised name. A renamed cast member the model writes slightly differently is matched by name
similarity (>= 0.9), and the match is reported in the audit.
"""
from __future__ import annotations

import difflib
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.preproduction.models import BreakdownElement

KINDS = ("scene", "beat", "character", "location", "prop")
LIST_OF = {"character": "cast", "location": "locations", "prop": "props"}
LABEL = {"scene": "Scene", "beat": "Beat", "character": "Cast", "location": "Location", "prop": "Prop"}
FUZZY = 0.9


def norm(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (name or "").lower()).split())


def key_of(kind: str, data: dict) -> str:
    return str(data.get("id", "")).strip() if kind in ("scene", "beat") else norm(data.get("name", ""))


def label(kind: str, data: dict, key: str) -> str:
    return f"{LABEL[kind]} {data.get('id') or data.get('name') or key}"


@dataclass
class Proposed:
    kind: str
    key: str
    data: dict
    parent_key: str | None
    position: int
    lines: tuple[int, int] | None    # as the model gave them, checked later


def flatten(data: dict) -> list[Proposed]:
    """Every scene, beat, character, location and prop of a model breakdown, in order."""
    out: list[Proposed] = []
    pos = 0
    for act in data.get("acts", []):
        for sc in act.get("scenes", []):
            scene = {k: v for k, v in sc.items() if k != "beats"}
            out.append(Proposed("scene", key_of("scene", sc), scene, str(act.get("id", "")), pos,
                                _pair(sc.get("script_lines"))))
            pos += 1
            for bt in sc.get("beats", []):
                out.append(Proposed("beat", key_of("beat", bt), dict(bt), key_of("scene", sc), pos,
                                    _pair(bt.get("script_lines"))))
                pos += 1
    for kind, list_name in LIST_OF.items():
        for i, el in enumerate(data.get(list_name, [])):
            first = el.get("first_line")
            out.append(Proposed(kind, key_of(kind, el), dict(el), None, i,
                                (first, first) if isinstance(first, int) else None))
    return [p for p in out if p.key]


def _pair(v) -> tuple[int, int] | None:
    if isinstance(v, list | tuple) and len(v) == 2 and all(isinstance(x, int) for x in v):
        return int(v[0]), int(v[1])
    return None


def in_range(lines: tuple[int, int] | None, n_lines: int) -> bool:
    return lines is not None and 1 <= lines[0] <= lines[1] <= n_lines


def elements(db: DB, project_id: uuid.UUID) -> list[BreakdownElement]:
    return list(db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == project_id)
                           .order_by(BreakdownElement.kind, BreakdownElement.position, BreakdownElement.key)))


@dataclass
class Merged:
    live: list[BreakdownElement] = field(default_factory=list)
    audit: list[str] = field(default_factory=list)


def merge(db: DB, company_id: uuid.UUID, project_id: uuid.UUID, data: dict, *, script_version_id: uuid.UUID,
          n_lines: int, version_n: int) -> Merged:
    """Apply one model run to the project's elements; returns the live elements and the merge audit."""
    existing = {(e.kind, e.key): e for e in elements(db, project_id)}
    seen: set[uuid.UUID] = set()
    out = Merged()
    for p in flatten(data):
        el = existing.get((p.kind, p.key))
        if el is None and p.kind == "character":
            el = _fuzzy(existing, p, seen, out.audit)
        if el is not None and el.id in seen:
            out.audit.append(f"{label(p.kind, p.data, p.key)} appears twice; the second was dropped.")
            continue
        lines = p.lines if in_range(p.lines, n_lines) else None
        if el is None:
            el = BreakdownElement(company_id=company_id, project_id=project_id, kind=p.kind, key=p.key,
                                  origin="model", overrides={}, removed=False, first_version=version_n)
            db.add(el)
            db.flush()
            existing[(p.kind, p.key)] = el
        seen.add(el.id)
        el.model_data = p.data
        el.parent_key = p.parent_key
        el.position = p.position
        if el.removed:
            out.audit.append(f"{label(p.kind, el.data, p.key)} was proposed again and stays removed.")
            continue
        if lines is None:
            what = f"lines {p.lines[0]}–{p.lines[1]} are outside the script" if p.lines else "no lines given"
            out.audit.append(f"{label(p.kind, el.data, p.key)}: no script link ({what}).")
        if not ("script_lines" in (el.overrides or {}) or "first_line" in (el.overrides or {})):
            el.line_start, el.line_end = lines if lines else (None, None)
            el.script_version_id = script_version_id if lines else None
        el.last_version = version_n
        out.live.append(el)
    for el in existing.values():
        if el.id not in seen and el.origin == "you" and not el.removed:
            el.last_version = version_n
            out.live.append(el)
    db.flush()
    return out


def _fuzzy(existing: dict, p: Proposed, seen: set, audit: list[str]) -> BreakdownElement | None:
    best, score = None, 0.0
    for (kind, key), el in existing.items():
        if kind != "character" or el.id in seen:
            continue
        r = difflib.SequenceMatcher(None, p.key, key).ratio()
        if r > score:
            best, score = el, r
    if best is not None and score >= FUZZY:
        audit.append(f"Cast '{p.data.get('name')}' matched '{best.model_data.get('name', best.key)}' "
                     f"(similarity {score:.2f}).")
        return best
    return None


def live(db: DB, project_id: uuid.UUID, latest_n: int | None) -> list[BreakdownElement]:
    """The elements in the latest version: the ones it listed, plus a person's additions."""
    return [e for e in elements(db, project_id)
            if not e.removed and (e.last_version == latest_n or e.origin == "you")]


def effective(e: BreakdownElement) -> dict:
    """An element's data as a version shows it: overrides on top, its id, and its checked line link."""
    d = dict(e.data)
    if e.kind in ("scene", "beat"):
        d["id"] = e.key
        d["script_lines"] = [e.line_start, e.line_end] if e.line_start is not None else None
    else:
        d["first_line"] = e.line_start
    return d


def snapshot(els: list[BreakdownElement], base: dict, audit: list[str]) -> dict:
    """The breakdown JSON from the live elements' effective data; acts, logline and budgets from `base`
    (the model's latest output); `audit` is the model's audit with the merge notes."""
    scenes = sorted((e for e in els if e.kind == "scene"), key=lambda e: (e.position, e.key))
    beats = sorted((e for e in els if e.kind == "beat"), key=lambda e: (e.position, e.key))
    acts = [{"id": str(a.get("id", "")), "title": a.get("title", ""), "purpose": a.get("purpose", ""),
             "scenes": []} for a in base.get("acts", [])]
    by_act = {a["id"]: a for a in acts}
    for sc in scenes:
        act = by_act.get(sc.parent_key or "")
        if act is None:
            act = {"id": sc.parent_key or "added", "title": "Added", "purpose": "", "scenes": []}
            acts.append(act)
            by_act[act["id"]] = act
        d = {**effective(sc), "beats": [effective(b) for b in beats if b.parent_key == sc.key]}
        act["scenes"].append(d)
    out = {"logline": base.get("logline", ""), "acts": acts}
    for kind, list_name in LIST_OF.items():
        out[list_name] = [effective(e) for e in sorted((e for e in els if e.kind == kind), key=lambda e: (e.position, e.key))]
    out["budgets"] = dict(base.get("budgets") or {})
    out["audit"] = list(audit)
    return out


def counts(data: dict) -> dict:
    """Budget counts recomputed from the breakdown itself, shown beside the model's numbers."""
    beats = [b for a in data.get("acts", []) for s in a.get("scenes", []) for b in s.get("beats", [])]
    said = [b for b in beats if str(b.get("said", "")).strip()]
    vo = [b for b in said if "V.O." in str(b.get("said", "")).upper()]
    return {"runtime_seconds": round(sum(float(b.get("seconds") or 0) for b in beats), 1),
            "tracked_faces": sum(1 for c in data.get("cast", []) if c.get("tracked")),
            "vo_share_percent": round(100 * len(vo) / len(said)) if said else 0,
            "scenes": sum(len(a.get("scenes", [])) for a in data.get("acts", [])),
            "beats": len(beats), "cast": len(data.get("cast", [])),
            "locations": len(data.get("locations", [])), "props": len(data.get("props", []))}
