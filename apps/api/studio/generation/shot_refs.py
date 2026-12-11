# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shot references: the pictures a shot's keyframes are made from, each saying what it carries.

Seeding (first open, or "re-seed") proposes, for the shot's beat:
- the held lock plate of each character in it (role identity),
- the kept pictures of its location and props (role location / prop; a character's kept pictures tagged
  wardrobe, costume or outfit come in as wardrobe),
- the moodboard references pinned to the shot (role style).
Characters in the beat are the scene's characters named in the beat (or the shot's action and prompt),
all of the scene's characters when none is named; the location is the scene's; props are the project's
props named in the beat or the shot.

Flags: two references teach the same thing when they share a role and a subject asset, or their pictures
are near-identical (dHash Hamming distance <= 6). A model limit warning lists, in `position` order, the
references that would be sent to the chosen model and the ones left out.
"""
from __future__ import annotations

import dataclasses
import io
import logging
import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DB

from studio.generation.models import ShotReference

log = logging.getLogger("studio.generation")

ROLES = ("identity", "wardrobe", "location", "prop", "style", "light", "pose", "composition", "start_frame")
ROLE_LABELS = {"start_frame": "start frame"}
SOURCE_KINDS = ("lock_plate", "asset_picture", "pinned", "keyframe", "upload")
DUPLICATE_DISTANCE = 6
WARDROBE_TAGS = {"wardrobe", "costume", "outfit"}
MISSING_ROLE = "Say what this reference carries: pick a role (" + ", ".join(
    ROLE_LABELS.get(r, r) for r in ROLES) + ")."
SAME_THING = "teaches the same thing"


# --- picture hashes --------------------------------------------------------------------------------

def dhash(data: bytes) -> int | None:
    """64-bit difference hash as a signed bigint, or None when the bytes are not a picture."""
    try:
        import imagehash
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            h = imagehash.dhash(im, hash_size=8)
    except Exception:  # noqa: BLE001 - video or unreadable: no picture flag for it
        return None
    v = int(str(h), 16)
    return v - (1 << 64) if v >= (1 << 63) else v


def distance(a: int, b: int) -> int:
    return bin((a ^ b) & ((1 << 64) - 1)).count("1")


def media_hash(db: DB, media_id: uuid.UUID) -> tuple[int | None, str | None]:
    """(dHash, sha256) of a stored media item; (None, None) when it is gone."""
    from studio.db.models import Asset
    from studio.media.store import get_store
    a = db.get(Asset, media_id)
    if a is None:
        return None, None
    if not a.content_type.startswith("image/"):
        return None, a.sha256
    try:
        return dhash(get_store().get(a.key)), a.sha256
    except Exception as e:  # noqa: BLE001
        log.warning("could not read media %s for its hash: %s", media_id, e)
        return None, a.sha256


# --- what is in the shot ---------------------------------------------------------------------------

@dataclasses.dataclass
class BeatCast:
    characters: list[Any]   # LibraryAsset rows
    location: Any | None
    props: list[Any]


def _named(text: str, name: str) -> bool:
    from studio.preproduction.complexity import people_named
    return bool(people_named(text, [name]))


def _prop_named(text: str, name: str) -> bool:
    return bool(name) and re.search(rf"\b{re.escape(name)}\b", text or "", re.I) is not None


def beat_cast(db: DB, shot: Any) -> BeatCast:
    """The library assets of the characters, location and props in the shot's beat."""
    from studio.preproduction.breakdown.merge import norm
    from studio.preproduction.models import BreakdownElement, LibraryAsset
    els = db.scalars(select(BreakdownElement).where(BreakdownElement.project_id == shot.project_id,
                                                    BreakdownElement.removed.is_(False))).all()
    scene = next((e for e in els if e.id == shot.scene_element_id), None)
    beat = next((e for e in els if e.kind == "beat" and shot.beat_key and e.key == shot.beat_key), None)
    sd, bd = (scene.data if scene else {}), (beat.data if beat else {})
    text = " ".join(str(x or "") for x in (bd.get("shown"), bd.get("said"), bd.get("iconic_frame"),
                                            shot.action, shot.keyframe_prompt))
    by_key = {(e.kind, e.key): e for e in els if e.kind in ("character", "location", "prop")}

    def asset(kind: str, name: str):
        e = by_key.get((kind, norm(name)))
        if e is None or e.asset_id is None:
            return None
        a = db.get(LibraryAsset, e.asset_id)
        return a if a is not None and a.archived_at is None else None

    names = [str(n) for n in sd.get("characters") or []]
    in_beat = [n for n in names if _named(text, n)] or names
    chars = [a for a in (asset("character", n) for n in in_beat) if a is not None]
    loc = asset("location", str(sd.get("location") or "")) if sd.get("location") else None
    props = []
    for e in els:
        if e.kind == "prop" and e.asset_id and _prop_named(text, str(e.data.get("name") or e.key)):
            a = db.get(LibraryAsset, e.asset_id)
            if a is not None and a.archived_at is None:
                props.append(a)
    return BeatCast(chars, loc, props)


@dataclasses.dataclass
class Proposal:
    source_kind: str
    media_id: uuid.UUID
    role: str
    reference_id: uuid.UUID | None = None
    lock_id: uuid.UUID | None = None
    subject_asset_id: uuid.UUID | None = None
    note: str = ""


def proposals(db: DB, shot: Any) -> list[Proposal]:
    from studio.preproduction.library import held_lock
    from studio.references.models import Reference, ReferenceLink
    cast = beat_cast(db, shot)
    out: list[Proposal] = []

    def kept(asset_id: uuid.UUID) -> list[Any]:
        return list(db.scalars(select(Reference).join(ReferenceLink, ReferenceLink.reference_id == Reference.id).where(
            ReferenceLink.target_kind == "asset", ReferenceLink.target_id == asset_id, Reference.status == "kept",
            Reference.media_id.is_not(None)).order_by(Reference.created_at)))

    for a in cast.characters:
        lock = held_lock(db, a.id)
        if lock is not None and lock.plate_media_id is not None:
            out.append(Proposal("lock_plate", lock.plate_media_id, "identity", lock_id=lock.id,
                                subject_asset_id=a.id, note=f"{a.name}, lock v{lock.n}"))
        for r in kept(a.id):
            if WARDROBE_TAGS & {t.lower() for t in r.tags or []}:
                out.append(Proposal("asset_picture", r.media_id, "wardrobe", reference_id=r.id,
                                    subject_asset_id=a.id, note=r.title or a.name))
    for a, role in ([(cast.location, "location")] if cast.location else []) + [(p, "prop") for p in cast.props]:
        for r in kept(a.id):
            out.append(Proposal("asset_picture", r.media_id, role, reference_id=r.id, subject_asset_id=a.id,
                                note=r.title or a.name))
    pinned = db.scalars(select(Reference).join(ReferenceLink, ReferenceLink.reference_id == Reference.id).where(
        ReferenceLink.target_kind == "shot", ReferenceLink.target_id == shot.id, Reference.status == "kept",
        Reference.media_id.is_not(None)).order_by(Reference.created_at))
    for r in pinned:
        out.append(Proposal("pinned", r.media_id, "style", reference_id=r.id, note=r.title or ""))
    seen: set[tuple] = set()
    unique = []
    for p in out:
        k = (p.media_id, p.role)
        if k not in seen:
            seen.add(k)
            unique.append(p)
    return unique


# --- rows ------------------------------------------------------------------------------------------

def rows(db: DB, shot_id: uuid.UUID) -> list[ShotReference]:
    return list(db.scalars(select(ShotReference).where(ShotReference.shot_id == shot_id)
                           .order_by(ShotReference.position, ShotReference.created_at)))


def _next_position(db: DB, shot_id: uuid.UUID) -> int:
    return (db.scalar(select(func.max(ShotReference.position)).where(ShotReference.shot_id == shot_id)) or 0) + 1


def add(db: DB, shot: Any, *, media_id: uuid.UUID, role: str | None, source_kind: str = "upload",
        note: str = "", reference_id=None, lock_id=None, keyframe_id=None, subject_asset_id=None,
        origin: str = "you", created_by=None, position: int | None = None) -> ShotReference:
    if not role or role not in ROLES:
        raise ValueError(MISSING_ROLE)
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f"source_kind must be one of {', '.join(SOURCE_KINDS)}")
    phash, _sha = media_hash(db, media_id)
    r = ShotReference(company_id=shot.company_id, shot_id=shot.id, source_kind=source_kind, reference_id=reference_id,
                      lock_id=lock_id, keyframe_id=keyframe_id, media_id=media_id, subject_asset_id=subject_asset_id,
                      role=role, note=note or "", position=position if position is not None else _next_position(db, shot.id),
                      phash=phash, origin=origin, created_by=created_by)
    db.add(r)
    db.flush()
    return r


def seed(db: DB, shot: Any, *, created_by=None, replace: bool = True) -> list[ShotReference]:
    """Propose the shot's references; with `replace`, earlier seeded rows go and the director's stay."""
    if replace:
        db.execute(delete(ShotReference).where(ShotReference.shot_id == shot.id, ShotReference.origin == "seeded"))
        db.flush()
    have = {(r.media_id, r.role) for r in rows(db, shot.id)}
    for p in proposals(db, shot):
        if (p.media_id, p.role) in have:
            continue
        add(db, shot, media_id=p.media_id, role=p.role, source_kind=p.source_kind, note=p.note,
            reference_id=p.reference_id, lock_id=p.lock_id, subject_asset_id=p.subject_asset_id,
            origin="seeded", created_by=created_by)
    return rows(db, shot.id)


def ensure_seeded(db: DB, shot: Any, *, created_by=None) -> list[ShotReference]:
    """First open: seed when the shot has no references yet."""
    existing = rows(db, shot.id)
    return existing if existing else seed(db, shot, created_by=created_by, replace=False)


# --- flags -----------------------------------------------------------------------------------------

def duplicates(refs: Sequence[ShotReference]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """For each reference, the others that teach the same thing, and why."""
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            why = None
            if a.role == b.role and a.subject_asset_id and a.subject_asset_id == b.subject_asset_id:
                why = "same_subject"
            elif a.phash is not None and b.phash is not None and distance(a.phash, b.phash) <= DUPLICATE_DISTANCE:
                why = "near_identical"
            if why:
                out.setdefault(a.id, []).append({"with": b.id, "reason": why})
                out.setdefault(b.id, []).append({"with": a.id, "reason": why})
    return out


def limit_warning(refs: Sequence[ShotReference], max_refs: int | None, model_label: str = "the model") -> dict | None:
    """Which references would be sent when the model takes fewer than the shot has (None when all fit)."""
    if max_refs is None or len(refs) <= max_refs:
        return None
    ordered = sorted(refs, key=lambda r: (r.position, r.created_at))
    sent, left = ordered[:max_refs], ordered[max_refs:]
    return {"max_refs": max_refs, "sent": [r.id for r in sent], "left_out": [r.id for r in left],
            "message": f"{model_label} takes {max_refs} reference{'s' if max_refs != 1 else ''}; this shot has "
                       f"{len(refs)}. The first {max_refs} in order are sent; reorder to choose."}


def reorder(db: DB, shot_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
    by_id = {r.id: r for r in rows(db, shot_id)}
    if set(ids) != set(by_id):
        raise ValueError("List every reference of the shot exactly once.")
    for n, i in enumerate(ids, start=1):
        by_id[i].position = n
    db.flush()


def snapshot(db: DB, shot_id: uuid.UUID, limit: int | None = None) -> list[dict[str, Any]]:
    """The shot's references as a keyframe records them: media, checksum, role, where it came from."""
    from studio.db.models import Asset
    out = []
    refs = rows(db, shot_id)
    if limit is not None:
        refs = refs[:limit]
    for r in refs:
        a = db.get(Asset, r.media_id)
        out.append({"media_id": str(r.media_id), "sha256": a.sha256 if a else None, "role": r.role, "note": r.note,
                    "source": r.source_kind, "shot_reference_id": str(r.id),
                    "lock_id": str(r.lock_id) if r.lock_id else None,
                    "subject_asset_id": str(r.subject_asset_id) if r.subject_asset_id else None,
                    "content_type": a.content_type if a else "image/png"})
    return out
