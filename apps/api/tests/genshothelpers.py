# SPDX-License-Identifier: AGPL-3.0-or-later
"""A shot 12B whose beat has Nell (held lock with a plate) and the safety lamp (a kept picture), for
shot-reference and keyframe tests. Rows are written directly; pictures go through the media store."""
import dataclasses
import hashlib
import io
import random
import uuid

from PIL import Image

from studio.db import tenant_session
from studio.db.models import Asset
from studio.media.store import get_store
from studio.preproduction.models import BreakdownElement, CharacterLock, LibraryAsset, Shot
from studio.references.models import Reference, ReferenceLink

NELL_DESCRIPTOR = ("Nell Achterberg, 34, wiry build, weathered olive skin, short ash-blonde hair, a thin scar "
                   "through the left eyebrow, grey-green eyes")


def picture(seed: int, nudge: int = 0) -> bytes:
    """A 64x64 PNG of random blocks; `nudge` brightens it slightly (still near-identical by dHash)."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (64, 64))
    px = im.load()
    blocks = [[rnd.randint(0, 255) for _ in range(8)] for _ in range(8)]
    for y in range(64):
        for x in range(64):
            v = min(255, blocks[y // 8][x // 8] + nudge)
            px[x, y] = (v, v, v)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def media(db, company_id, project_id, data: bytes, name="pic.png") -> uuid.UUID:
    aid = uuid.uuid4()
    key = f"{company_id}/{project_id}/{aid}"
    get_store().put(key, data, "image/png")
    db.add(Asset(id=aid, company_id=company_id, project_id=project_id, key=key, filename=name,
                 content_type="image/png", size=len(data), sha256=hashlib.sha256(data).hexdigest()))
    db.flush()
    return aid


@dataclasses.dataclass
class Scene:
    project_id: str
    shot_id: str
    nell_id: str
    lamp_id: str
    lock_id: str
    plate_media: str
    lamp_media: str
    lamp_ref: str


def kept_picture(db, company_id, project_id, asset_id, data: bytes, title: str, tags=()) -> tuple[uuid.UUID, uuid.UUID]:
    m = media(db, company_id, project_id, data, f"{title}.png")
    r = Reference(company_id=company_id, project_id=project_id, media_id=m, status="kept", origin="upload",
                  title=title, tags=list(tags))
    db.add(r)
    db.flush()
    db.add(ReferenceLink(reference_id=r.id, target_kind="asset", target_id=asset_id, company_id=company_id))
    db.flush()
    return r.id, m


def lock(db, company_id, asset_id, plate: uuid.UUID, n: int, descriptor: str, state: str = "held") -> CharacterLock:
    lk = CharacterLock(company_id=company_id, asset_id=asset_id, n=n, descriptor=descriptor, plate_media_id=plate,
                       state=state)
    db.add(lk)
    db.flush()
    return lk


def scene_12b(person, project_id: str | None = None) -> Scene:
    pid = project_id or person.project("Lighthouse")["id"]
    c, p = uuid.UUID(person.company_id), uuid.UUID(pid)
    with tenant_session(person.company_id) as db:
        nell = LibraryAsset(company_id=c, project_id=p, kind="character", name="Nell")
        lamp = LibraryAsset(company_id=c, project_id=p, kind="prop", name="Safety lamp")
        bram = LibraryAsset(company_id=c, project_id=p, kind="character", name="Bram")
        db.add_all([nell, lamp, bram])
        db.flush()
        scene = BreakdownElement(company_id=c, project_id=p, kind="scene", key="12", model_data={
            "id": "12", "characters": ["Nell", "Bram"], "location": "Lamp room"})
        beat = BreakdownElement(company_id=c, project_id=p, kind="beat", key="12B", parent_key="12", model_data={
            "id": "12B", "shown": "Nell lifts the safety lamp to the glass", "said": "", "iconic_frame": ""})
        db.add_all([scene, beat,
                    BreakdownElement(company_id=c, project_id=p, kind="character", key="nell", asset_id=nell.id,
                                     model_data={"name": "Nell"}),
                    BreakdownElement(company_id=c, project_id=p, kind="character", key="bram", asset_id=bram.id,
                                     model_data={"name": "Bram"}),
                    BreakdownElement(company_id=c, project_id=p, kind="prop", key="safety lamp", asset_id=lamp.id,
                                     model_data={"name": "Safety lamp"})])
        db.flush()
        plate = media(db, c, p, picture(1), "nell-plate.png")
        lk = lock(db, c, nell.id, plate, 2, NELL_DESCRIPTOR)
        bram_plate = media(db, c, p, picture(9), "bram-plate.png")
        lock(db, c, bram.id, bram_plate, 1, "Bram, 60, broad, white beard")
        lamp_ref, lamp_media = kept_picture(db, c, p, lamp.id, picture(2), "safety lamp")
        shot = Shot(company_id=c, project_id=p, scene_element_id=scene.id, beat_key="12B", code="12B",
                    size="CU", lens_mm=35, keyframe_prompt="Nell lifts the safety lamp to the rain-streaked glass",
                    complexity_band=None)
        db.add(shot)
        db.flush()
        return Scene(pid, str(shot.id), str(nell.id), str(lamp.id), str(lk.id), str(plate), str(lamp_media),
                     str(lamp_ref))


def pass_gate_d(person, project_id: str) -> None:
    """Pass the gate that stands before generation (the references gate), as if approved."""
    from sqlalchemy import text as sql

    from studio.db import owner_engine
    from studio.projects import gates
    with tenant_session(person.company_id) as db:
        from studio.projects.stages import live_stages
        st = live_stages(db, uuid.UUID(project_id))
        blocker = gates.blocking_stage(st, "generation", {s.id: gates.latest_pass(db, s.id) for s in st if s.gate})
        if blocker is None:
            return
        sid = blocker.id
    with owner_engine().begin() as c:
        c.execute(sql("insert into gate_passes (company_id, project_id, stage_id, anyway, reason) "
                      "values (:c, :p, :s, true, 'test')"), {"c": person.company_id, "p": project_id, "s": str(sid)})


def set_models(person, draft="mock:image", final="mock:image", final_params=None, draft_params=None) -> None:
    from studio.generation import model_settings
    with tenant_session(person.company_id) as db:
        uid = uuid.UUID(person.me["user"]["id"])
        model_settings.put(db, person.company_id, None, "keyframe_draft", None, draft, draft_params or {}, uid)
        model_settings.put(db, person.company_id, None, "keyframe_final", None, final, final_params or {}, uid)
