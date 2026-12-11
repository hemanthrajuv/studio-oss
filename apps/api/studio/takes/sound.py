# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music and voice inside the project (music-and-voice spec).

Voices: one designed voice per character, versioned (`n`). `quote_design` asks the project's voice
model for candidate takes from the written description (`audio.voice_design`, three by default);
`keep` makes one candidate the version's reference and supersedes the character's older kept version.

Lines: seeded from the approved breakdown's Said fields, one per spoken beat, with the speaker found
from a `NAME:` prefix, else the beat's single character, else the scene's single character, else left
for the maker to set; a leading `(direction)` becomes the acting direction. `quote_line` clones the
line from the character's kept voice (`audio.voice_clone`, the reference as role `voice`): the voice is
never redesigned per line, and the clip records the voice version.

Music cues: read from the approved music card's cue sheet. A cue's length is the sum of the planned
shot seconds over its scenes (or its beats' planned seconds where a scene has no shots yet); its tempo
is the beat grid track's when one is set, else a number in the cue's tempo. `quote_cue` asks the
project's music model for it (`audio.music`, seconds, bpm).

Every output is an `audio_clips` row with placement hints for the timeline
(`{scene_key, beat_key, shot_id, offset_s}`), written when its quote is accepted and filled when the run
stores its audio. Runs are `gen.run` jobs with target kind `audio_clip` or `voice`.
"""
from __future__ import annotations

import logging
import pathlib
import random
import re
import tempfile
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset
from studio.generation import catalog, events, model_settings, quotes, runner
from studio.generation.models import Quote
from studio.generation.providers.contract import GenRequest, Reference
from studio.projects.errors import ApiError
from studio.takes import ops
from studio.takes.models import AudioClip, Voice, VoiceLine

log = logging.getLogger(__name__)

DESIGN, LINE, CUE = "voice_design", "voice_line", "music_cue"
VOICE_STEP, MUSIC_STEP = "voice", "music"
DEFAULT_CANDIDATES = 3
NAME_PREFIX = re.compile(r"^\s*([A-Za-z][\w .'-]{0,40}?)\s*(?:\((?:V\.?O\.?|O\.?S\.?|CONT'?D)\))?\s*:\s*(.+)$", re.S)
DIRECTION = re.compile(r"^\s*\(([^)]{1,200})\)\s*(.*)$", re.S)
BPM = re.compile(r"(\d+(?:\.\d+)?)\s*(?:bpm|BPM)")


def refused(code: str, detail: str, status: int = 409, **extra: Any) -> ApiError:
    return ApiError(status, code, detail, **extra)


def _model(db: DB, auth, project_id, step: str, op: str, model_id: str | None):
    try:
        if model_id:
            params: dict[str, Any] = {}
        else:
            res = model_settings.resolve(db, auth.company_id, project_id, step)
            model_id, params = res.model_id, res.params
        cm = model_settings.validate(db, auth.company_id, step, model_id)
    except model_settings.SettingRefused as e:
        raise refused(e.code, e.message) from None
    if op not in cm.spec.operations:
        raise refused("wrong_operation", f"{cm.spec.label} cannot do {op}; choose another model for the "
                                         f"{step} step in Settings → Models.")
    return model_id, params, cm


def _seed(cm: catalog.CatalogModel) -> int | None:
    return random.SystemRandom().randrange(1, 2**31 - 1) if cm.spec.supports_seed else None


def _create(db: DB, auth, project_id, purpose: str, runs: list[quotes.RunSpec], context: dict, via: str) -> Quote:
    try:
        return quotes.create(db, auth, project_id, purpose=purpose, runs=runs, context=context, via=via)
    except quotes.QuoteError as e:
        raise refused(e.error, e.detail) from None


def _job_state(db: DB, key: str, value: str) -> tuple[str | None, str | None]:
    row = db.execute(text(f"select state, error from jobs where input->'target'->>'{key}' = :v "
                          "order by created_at desc limit 1"), {"v": value}).first()
    return (row[0], row[1]) if row else (None, None)


# --- voices ----------------------------------------------------------------------------------------

def character(db: DB, project_id: uuid.UUID, asset_id: uuid.UUID):
    from studio.preproduction.models import LibraryAsset
    a = db.get(LibraryAsset, asset_id)
    if a is None or a.project_id not in (project_id, None) or a.kind != "character":
        raise refused("not_found", "No such character in this project.", 404)
    return a


def create_voice(db: DB, auth, project, character_asset_id: uuid.UUID, description: str) -> Voice:
    description = (description or "").strip()
    if not description:
        raise refused("invalid", "Describe the voice: age, timbre, accent, pace.", 422)
    character(db, project.id, character_asset_id)
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
               {"k": f"voice-n:{project.id}:{character_asset_id}"})
    n = int(db.scalar(select(func.coalesce(func.max(Voice.n), 0)).where(
        Voice.project_id == project.id, Voice.character_asset_id == character_asset_id)) or 0) + 1
    v = Voice(company_id=auth.company_id, project_id=project.id, character_asset_id=character_asset_id, n=n,
              description=description, state="draft", created_by=auth.user_id)
    db.add(v)
    db.flush()
    return v


def quote_design(db: DB, auth, project, v: Voice, *, count: int = DEFAULT_CANDIDATES, model_id: str | None = None,
                 via: str = "app") -> Quote:
    if v.state in ("kept", "superseded"):
        raise refused("voice_kept", f"Version {v.n} is already kept; describe a new version to design again.")
    model_id, params, cm = _model(db, auth, project.id, VOICE_STEP, "audio.voice_design", model_id)
    req = GenRequest(model_id=model_id, operation="audio.voice_design", prompt=v.description, count=count,
                     seed=_seed(cm), params=params)
    return _create(db, auth, project.id, DESIGN,
                   [quotes.RunSpec(req, {"kind": "voice", "voice_id": str(v.id)},
                                   label=f"{count} voice candidates")],
                   {"voice_id": str(v.id), "character_asset_id": str(v.character_asset_id), "kind": "voice_design"},
                   via)


def on_accept_design(db: DB, q: Quote, index: int, run: dict[str, Any]) -> dict[str, Any]:
    target = dict(run.get("target") or {})
    v = db.get(Voice, uuid.UUID(target["voice_id"]))
    if v is not None:
        v.state, v.model_id = "designing", run["request"]["model_id"]
        db.flush()
    return target


def on_stored_voice(db: DB, target: dict[str, Any], run, asset_ids: list[uuid.UUID]) -> None:
    v = db.get(Voice, uuid.UUID(target["voice_id"]))
    if v is None:
        return
    start = len(v.candidates or [])
    v.candidates = list(v.candidates or []) + [
        {"media_id": str(a), "n": start + i + 1, "run_id": str(run.id), "seed": run.request.get("seed")}
        for i, a in enumerate(asset_ids)]
    db.flush()
    events.output_completed("voice", v.id)


def design_status(db: DB, v: Voice) -> dict[str, Any]:
    state, error = _job_state(db, "voice_id", str(v.id))
    return {"job_state": state, "error": error if state in ("failed", "cancelled") else None}


def keep(db: DB, v: Voice, media_id: uuid.UUID) -> Voice:
    if str(media_id) not in {c.get("media_id") for c in v.candidates or []}:
        raise refused("not_a_candidate", f"That take is not one of version {v.n}'s candidates.", 422)
    if v.state == "superseded":
        raise refused("voice_superseded", f"Version {v.n} was replaced by a later version.")
    for old in db.scalars(select(Voice).where(Voice.project_id == v.project_id, Voice.state == "kept",
                                              Voice.character_asset_id == v.character_asset_id, Voice.id != v.id)):
        old.state = "superseded"
    v.reference_media_id, v.state = media_id, "kept"
    db.flush()
    return v


def current_voice(db: DB, project_id: uuid.UUID, character_asset_id: uuid.UUID) -> Voice | None:
    return db.scalar(select(Voice).where(Voice.project_id == project_id, Voice.character_asset_id == character_asset_id,
                                         Voice.state == "kept").order_by(Voice.n.desc()).limit(1))


# --- lines -----------------------------------------------------------------------------------------

def _names(els) -> dict[str, uuid.UUID]:
    out = {}
    for e in els:
        if e.kind == "character" and e.asset_id is not None:
            for n in (e.data.get("name"), e.key):
                if n:
                    out[str(n).strip().lower()] = e.asset_id
    return out


def _cast(names: list[Any], known: dict[str, uuid.UUID]) -> list[uuid.UUID]:
    found = []
    for n in names or []:
        a = known.get(str(n).strip().lower())
        if a is not None and a not in found:
            found.append(a)
    return found


def detect(said: str, beat_cast: list[Any], scene_cast: list[Any],
           known: dict[str, uuid.UUID]) -> tuple[uuid.UUID | None, str, str]:
    """(speaker, text, direction) of one beat's Said."""
    speaker, body = None, said.strip()
    m = NAME_PREFIX.match(body)
    if m and m.group(1).strip().lower() in known:
        speaker, body = known[m.group(1).strip().lower()], m.group(2).strip()
    direction = ""
    d = DIRECTION.match(body)
    if d and d.group(2).strip():
        direction, body = d.group(1).strip(), d.group(2).strip()
    if speaker is None:
        for cast in (_cast(beat_cast, known), _cast(scene_cast, known)):
            if len(cast) == 1:
                speaker = cast[0]
                break
    return speaker, body, direction


def seed_lines(db: DB, auth, project) -> list[VoiceLine]:
    """Propose one line per spoken beat of the approved breakdown; beats that already have a line are
    left alone, so seeding again adds only new beats."""
    from studio.preproduction import cards
    _item, version = cards.approved_breakdown(db, project.id)
    els = cards.elements(db, project.id, up_to=version.n)
    known = _names(els)
    scenes = {e.key: e for e in els if e.kind == "scene"}
    have = set(db.scalars(select(VoiceLine.beat_element_id).where(VoiceLine.project_id == project.id,
                                                                   VoiceLine.beat_element_id.is_not(None))))
    pos = int(db.scalar(select(func.coalesce(func.max(VoiceLine.position), 0)).where(
        VoiceLine.project_id == project.id)) or 0)
    beats = sorted((e for e in els if e.kind == "beat"),
                   key=lambda b: ((scenes[b.parent_key].position if b.parent_key in scenes else 1 << 30),
                                  b.position, b.key))
    made = []
    for b in beats:
        said = str(b.data.get("said") or "").strip()
        if not said or b.id in have:
            continue
        sc = scenes.get(b.parent_key)
        speaker, body, direction = detect(said, b.data.get("characters") or [],
                                          (sc.data.get("characters") if sc else None) or [], known)
        pos += 1
        line = VoiceLine(company_id=auth.company_id, project_id=project.id, character_asset_id=speaker,
                         beat_element_id=b.id, scene_key=b.parent_key, beat_key=b.key, text=body, direction=direction,
                         position=pos, created_by=auth.user_id)
        db.add(line)
        made.append(line)
    db.flush()
    return made


def first_shot(db: DB, project_id: uuid.UUID, scene_key: str | None, beat_key: str | None):
    from studio.preproduction.order import film_order
    for s in film_order(db, project_id):
        if beat_key and s.beat_key == beat_key:
            return s
    if scene_key:
        sc_id = db.scalar(text("select id from breakdown_elements where project_id = :p and kind = 'scene' "
                               "and key = :k and not removed"), {"p": project_id, "k": scene_key})
        for s in film_order(db, project_id):
            if s.scene_element_id == sc_id:
                return s
    return None


def quote_line(db: DB, auth, project, line: VoiceLine, *, model_id: str | None = None, via: str = "app") -> Quote:
    if not (line.text or "").strip():
        raise refused("invalid", "Write the line before generating it.", 422)
    if line.character_asset_id is None:
        raise refused("no_speaker", "Say who speaks this line first.", 422)
    v = current_voice(db, project.id, line.character_asset_id)
    if v is None or v.reference_media_id is None:
        name = character(db, project.id, line.character_asset_id).name
        raise refused("no_voice", f"Keep a voice for {name} first: every line is cloned from that one voice.",
                      character_asset_id=str(line.character_asset_id))
    model_id, params, cm = _model(db, auth, project.id, VOICE_STEP, "audio.voice_clone", model_id)
    ref = db.get(Asset, v.reference_media_id)
    seed = _seed(cm)
    req = GenRequest(model_id=model_id, operation="audio.voice_clone", prompt=line.text.strip(), seed=seed,
                     references=[Reference(name="voice", role="voice", media_id=str(v.reference_media_id),
                                           sha256=ref.sha256 if ref else None,
                                           content_type=(ref.content_type if ref else None) or "audio/wav")],
                     params={**params, **({"direction": line.direction} if line.direction else {})})
    shot = first_shot(db, project.id, line.scene_key, line.beat_key)
    spec = {"kind": "voice", "voice_id": str(v.id), "line_id": str(line.id), "cue_key": None,
            "placement": {"scene_key": line.scene_key, "beat_key": line.beat_key,
                          "shot_id": str(shot.id) if shot else None, "offset_s": 0.0},
            "prompt_sent": line.text.strip(), "model_id": model_id, "provider_id": cm.provider_id, "seed": seed,
            "settings": {"voice_id": str(v.id), "voice_version": v.n, "direction": line.direction,
                         "reference_media_id": str(v.reference_media_id), "model_label": cm.spec.label,
                         "model_notes": cm.spec.notes}}
    return _create(db, auth, project.id, LINE,
                   [quotes.RunSpec(req, {"kind": "audio_clip", "clip": spec}, label="voice line")],
                   {"line_id": str(line.id), "voice_id": str(v.id), "kind": "voice_line"}, via)


# --- music cues ------------------------------------------------------------------------------------

def _music_card(db: DB, project_id: uuid.UUID) -> dict[str, Any]:
    from studio.preproduction.cards import CARD, MUSIC_KEY
    from studio.writing.models import WorkItem, WorkVersion
    it = db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == CARD,
                                          WorkItem.key == MUSIC_KEY))
    if it is None or it.approved_version_id is None:
        raise refused("music_card_not_approved", "Approve the music card first: cues come from its cue sheet.")
    data = dict(db.get(WorkVersion, it.approved_version_id).data or {})
    card = dict(data.get("card") or data)  # a card version keeps the model's card under "card"
    prompts = [{"cue": p.get("cue"), "prompt": p.get("text") or p.get("prompt") or ""}
               for p in (data.get("prompts") or card.get("prompts") or [])]
    return {**card, "prompts": prompts}


def cue_key(cue: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(cue or "").lower()).strip("-") or "cue"


def scene_units(spec: Any, scene_order: list[str], beat_scene: dict[str, str],
                beat_order: list[str] | None = None) -> list[tuple[str, str | None]]:
    """`"3–4"`, `"Scenes 3, 5"`, `"12B"`, `"1A-1C"` → [(scene_key, beat_key or None)], in the order given."""
    beat_order = beat_order or list(beat_scene)
    out: list[tuple[str, str | None]] = []
    for part in re.split(r"[,;&/]|\band\b", str(spec or "")):
        part = re.sub(r"(?i)\b(scenes?|sc\.?|beats?)\b", "", part).strip()
        if not part:
            continue
        m = re.fullmatch(r"(\w+)\s*(?:-|–|—|to)\s*(\w+)", part)
        if m and m.group(1) in scene_order and m.group(2) in scene_order:
            a, b = sorted((scene_order.index(m.group(1)), scene_order.index(m.group(2))))
            out += [(k, None) for k in scene_order[a:b + 1]]
        elif m and m.group(1) in beat_order and m.group(2) in beat_order:
            a, b = sorted((beat_order.index(m.group(1)), beat_order.index(m.group(2))))
            out += [(beat_scene[k], k) for k in beat_order[a:b + 1]]
        elif part in scene_order:
            out.append((part, None))
        elif part in beat_scene:
            out.append((beat_scene[part], part))
    seen, uniq = set(), []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def _grid_bpm(db: DB, project_id: uuid.UUID) -> float | None:
    from studio.preproduction.beatgrid.service import grid_of
    from studio.preproduction.models import MusicTrack
    track_id, _offset = grid_of(db, project_id)
    t = db.get(MusicTrack, track_id) if track_id else None
    return float(t.tempo_bpm) if t is not None and t.tempo_bpm else None


def cues(db: DB, project_id: uuid.UUID) -> list[dict[str, Any]]:
    from studio.preproduction import cards
    from studio.preproduction.order import film_order
    data = _music_card(db, project_id)
    els = cards.elements(db, project_id)
    scenes = sorted((e for e in els if e.kind == "scene"), key=lambda e: (e.position, e.key))
    scene_order = [e.key for e in scenes]
    scene_by_id = {e.id: e.key for e in scenes}
    pos = {k: i for i, k in enumerate(scene_order)}
    beats = sorted((e for e in els if e.kind == "beat" and e.parent_key in pos),
                   key=lambda b: (pos[b.parent_key], b.position, b.key))
    beat_scene = {b.key: b.parent_key for b in beats}
    shots = film_order(db, project_id)
    grid = _grid_bpm(db, project_id)
    prompts = {cue_key(p.get("cue")): (p.get("prompt") or "").strip() for p in data.get("prompts") or []}
    out = []
    for c in data.get("cues") or []:
        key = cue_key(c.get("cue"))
        units = scene_units(c.get("scenes"), scene_order, beat_scene, [b.key for b in beats])
        seconds, first = 0.0, None
        for sk, bk in units:
            mine = [s for s in shots if scene_by_id.get(s.scene_element_id) == sk and (bk is None or s.beat_key == bk)]
            if mine:
                seconds += sum(float(s.seconds or 0) for s in mine)
                first = first or mine[0]
            else:  # no shots planned yet: the breakdown's beat seconds
                seconds += sum(float(b.data.get("seconds") or 0) for b in beats
                               if b.parent_key == sk and (bk is None or b.key == bk))
        m = BPM.search(str(c.get("tempo") or ""))
        bpm, bpm_from = (grid, "beat grid") if grid else ((float(m.group(1)), "cue sheet") if m else (None, None))
        prompt = prompts.get(key) or ", ".join(str(c.get(k)) for k in ("feel", "tempo", "instrumentation") if c.get(k))
        out.append({"key": key, "cue": str(c.get("cue") or ""), "scenes": str(c.get("scenes") or ""),
                    "scene_keys": [u[0] for u in units], "beat_keys": [u[1] for u in units if u[1]],
                    "seconds": round(seconds, 3), "bpm": bpm, "bpm_from": bpm_from, "prompt": prompt,
                    "feel": c.get("feel"), "first_shot_id": str(first.id) if first else None})
    return out


def quote_cue(db: DB, auth, project, key: str, *, model_id: str | None = None, via: str = "app") -> Quote:
    cue = next((c for c in cues(db, project.id) if c["key"] == key), None)
    if cue is None:
        raise refused("not_found", "No such cue on the approved music card.", 404)
    if cue["seconds"] <= 0:
        raise refused("no_length", f"Cue {cue['cue']} covers no planned shots or beats ({cue['scenes'] or 'none'}).")
    if not cue["prompt"]:
        raise refused("no_prompt", f"Cue {cue['cue']} has no style prompt on the music card.")
    model_id, params, cm = _model(db, auth, project.id, MUSIC_STEP, "audio.music", model_id)
    seed = _seed(cm)
    req = GenRequest(model_id=model_id, operation="audio.music", prompt=cue["prompt"], seconds=cue["seconds"],
                     seed=seed, params={**params, **({"bpm": cue["bpm"]} if cue["bpm"] else {})})
    first_scene = cue["scene_keys"][0] if cue["scene_keys"] else None
    spec = {"kind": "music", "voice_id": None, "line_id": None, "cue_key": key,
            "placement": {"scene_key": first_scene, "beat_key": cue["beat_keys"][0] if cue["beat_keys"] else None,
                          "shot_id": cue["first_shot_id"], "offset_s": 0.0, "scene_keys": cue["scene_keys"]},
            "prompt_sent": cue["prompt"], "model_id": model_id, "provider_id": cm.provider_id, "seed": seed,
            "settings": {"seconds": cue["seconds"], "bpm": cue["bpm"], "bpm_from": cue["bpm_from"],
                         "cue": cue["cue"], "model_label": cm.spec.label, "model_notes": cm.spec.notes}}
    return _create(db, auth, project.id, CUE,
                   [quotes.RunSpec(req, {"kind": "audio_clip", "clip": spec}, label=f"music cue {cue['cue']}")],
                   {"cue_key": key, "kind": "music_cue", "seconds": cue["seconds"]}, via)


# --- clips -----------------------------------------------------------------------------------------

def _uuid(v) -> uuid.UUID | None:
    return uuid.UUID(v) if v else None


def on_accept_clip(db: DB, q: Quote, index: int, run: dict[str, Any]) -> dict[str, Any]:
    target = run.get("target") or {}
    if "clip" not in target and target.get("clip_id"):  # a retry: the same row runs again
        c = db.get(AudioClip, uuid.UUID(target["clip_id"]))
        if c is not None:
            c.state, c.error, c.quote_id = "queued", None, q.id
            db.flush()
        return dict(target)
    spec = target["clip"]
    c = AudioClip(company_id=q.company_id, project_id=q.project_id, kind=spec["kind"], voice_id=_uuid(spec.get("voice_id")),
                  line_id=_uuid(spec.get("line_id")), cue_key=spec.get("cue_key"), placement=spec.get("placement") or {},
                  prompt_sent=spec.get("prompt_sent") or "", model_id=spec["model_id"], provider_id=spec["provider_id"],
                  seed=spec.get("seed"), settings={**(spec.get("settings") or {}),
                                                   "params": run["request"].get("params") or {}},
                  quote_id=q.id, state="queued", created_by=q.created_by)
    db.add(c)
    db.flush()
    return {"kind": "audio_clip", "clip_id": str(c.id)}


def _audio_seconds(key: str) -> float | None:
    from studio.media.store import get_store
    store = get_store()
    try:
        with tempfile.TemporaryDirectory(prefix="clip-") as tmp:
            path = store.local_path(key)
            if path is None or not pathlib.Path(path).is_file():
                path = pathlib.Path(tmp) / "clip"
                path.write_bytes(store.get(key))
            p = ops._run([ops.ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)])
            return float(p.stdout.strip())
    except Exception as e:  # noqa: BLE001 - the clip is kept; its length then comes from the request
        log.warning("could not probe audio %s: %s", key, e)
        return None


def _fill_duration(db: DB, c: AudioClip) -> None:
    a = db.get(Asset, c.media_id)
    secs = _audio_seconds(a.key) if a else None
    if secs is None:
        secs = (c.settings or {}).get("seconds")
    c.duration_s = Decimal(str(round(float(secs), 4))) if secs else None


def on_stored_clip(db: DB, target: dict[str, Any], run, asset_ids: list[uuid.UUID]) -> None:
    c = db.get(AudioClip, uuid.UUID(target["clip_id"]))
    if c is None:
        return
    c.media_id = asset_ids[0] if asset_ids else None
    c.state, c.run_id, c.error = ("ready" if asset_ids else "failed"), run.id, None
    if c.media_id is not None:
        _fill_duration(db, c)
    db.flush()
    events.output_completed("audio_clip", c.id)


def sync_clips(db: DB, clips: list[AudioClip]) -> None:
    """Bring queued/running clips up to date with their job without overwriting what the worker stored
    (conditional updates; a succeeded job heals its clip to ready): see `video.guarded_sync`."""
    from studio.takes.video import guarded_sync
    open_ = [c for c in clips if c.state in ("queued", "running") and c.quote_id is not None]
    written = guarded_sync(db, "audio_clips", "clip_id", open_)
    for c in written:
        if c.state == "ready" and c.duration_s is None:
            _fill_duration(db, c)
    if written:
        db.flush()


def choose(db: DB, c: AudioClip) -> AudioClip:
    if c.state != "ready":
        raise refused("clip_not_ready", "Only a finished clip can be chosen.")
    same = (AudioClip.line_id == c.line_id) if c.line_id else (AudioClip.cue_key == c.cue_key)
    for other in db.scalars(select(AudioClip).where(AudioClip.project_id == c.project_id, AudioClip.kind == c.kind,
                                                    same, AudioClip.id != c.id, AudioClip.chosen.is_(True))):
        other.chosen = False
    c.chosen = True
    db.flush()
    return c


def register() -> None:
    quotes.ACCEPT_HOOKS[DESIGN] = on_accept_design
    quotes.ACCEPT_HOOKS[LINE] = on_accept_clip
    quotes.ACCEPT_HOOKS[CUE] = on_accept_clip
    runner.TARGET_HOOKS["voice"] = on_stored_voice
    runner.TARGET_HOOKS["audio_clip"] = on_stored_clip


register()
