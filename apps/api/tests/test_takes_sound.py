# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 6 (music and voice) with the mock provider: design → keep → line cloned from the reference with
the voice version recorded; lines seeded from the approved breakdown's Said with speaker detection; music
cues from the approved music card (length summed over the cue's scenes, tempo from the beat grid);
placement hints; a local ComfyUI template quoted at zero cost with GPU time."""
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import media, scene_12b
from jobhelpers import clear_queue
from studio.db import tenant_session
from studio.generation import events, presets
from studio.generation.models import GenerationRun, ProviderAccount
from studio.generation.providers import registry
from studio.preproduction.models import BreakdownElement, MusicTrack, Shot
from studio.writing.models import WorkItem, WorkVersion
from videotakehelpers import run_quote_jobs, set_step


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_step(person, "voice", "mock:audio")
    set_step(person, "music", "mock:audio")
    sc = scene_12b(person)
    yield sc
    registry.reset()


def approve_breakdown(person, sc) -> None:
    """Scenes 3 and 4 (with planned shots) beside scene 12, spoken beats, and an approved breakdown."""
    c, p = uuid.UUID(person.company_id), uuid.UUID(sc.project_id)
    with tenant_session(person.company_id) as db:
        db.execute(text("update breakdown_elements set position = 12 where project_id = :p and kind = 'scene'"),
                   {"p": p})
        db.execute(text("update breakdown_elements set model_data = model_data || "
                        "'{\"said\": \"NELL: (whispering) Hold the light still.\"}' "
                        "where project_id = :p and kind = 'beat' and key = '12B'"), {"p": p})
        for key, pos, beats in (("3", 3, [("3A", "Bram mends the net", "We sail at dawn.", ["Bram"]),
                                          ("3B", "Gulls", "", [])]),
                                ("4", 4, [("4A", "The two at the door", "Who's there?", ["Nell", "Bram"])])):
            sc_el = BreakdownElement(company_id=c, project_id=p, kind="scene", key=key, position=pos,
                                     model_data={"id": key, "characters": ["Nell", "Bram"] if key == "4" else ["Bram"]})
            db.add(sc_el)
            db.flush()
            for i, (bk, shown, said, cast) in enumerate(beats):
                db.add(BreakdownElement(company_id=c, project_id=p, kind="beat", key=bk, parent_key=key, position=i,
                                        model_data={"id": bk, "shown": shown, "said": said, "characters": cast,
                                                    "seconds": 5}))
            if key == "3":
                for i, secs in enumerate((4, 2.5)):
                    db.add(Shot(company_id=c, project_id=p, scene_element_id=sc_el.id, beat_key="3A", code=f"3A{i}",
                                position=i, seconds=secs))
            # scene 4 has no shots yet: its beats' planned seconds count (5)
        item = WorkItem(company_id=c, project_id=p, kind="breakdown", key="", title="Breakdown")
        db.add(item)
        db.flush()
        v = WorkVersion(company_id=c, item_id=item.id, project_id=p, n=1, role="draft", body="", data={})
        db.add(v)
        db.flush()
        item.approved_version_id = v.id


def approve_music_card(person, sc, cues, prompts) -> None:
    c, p = uuid.UUID(person.company_id), uuid.UUID(sc.project_id)
    with tenant_session(person.company_id) as db:
        item = WorkItem(company_id=c, project_id=p, kind="card", key="music:score", title="Music")
        db.add(item)
        db.flush()
        v = WorkVersion(company_id=c, item_id=item.id, project_id=p, n=1, role="draft", body="",
                        data={"card": {"job": "Hold the dread.", "cues": cues},
                              "prompts": [{"label": f"Cue {x['cue']}", "text": x["prompt"], "cue": x["cue"]}
                                          for x in prompts]})
        db.add(v)
        db.flush()
        item.approved_version_id = v.id


def set_grid(person, sc, bpm) -> None:
    c, p = uuid.UUID(person.company_id), uuid.UUID(sc.project_id)
    with tenant_session(person.company_id) as db:
        m = media(db, c, p, b"RIFF....WAVE", "track.wav")
        t = MusicTrack(company_id=c, project_id=p, media_id=m, title="Temp", state="ready", tempo_bpm=bpm)
        db.add(t)
        db.flush()
        db.execute(text("update projects set beat_grid_track_id = :t where id = :p"), {"t": t.id, "p": p})


def bram_id(person, sc) -> str:
    with tenant_session(person.company_id) as db:
        return str(db.scalar(text("select id from library_assets where project_id = :p and name = 'Bram'"),
                             {"p": sc.project_id}))


def designed_and_kept(person, sc, character_id) -> dict:
    r = person.client.post(f"/api/projects/{sc.project_id}/voices",
                           json={"character_asset_id": character_id, "description": "Thirties, low, dry, Cornish"})
    assert r.status_code == 201, r.text
    v = r.json()
    r = person.client.post(f"/api/voices/{v['id']}/design/quote")
    assert r.status_code == 201, r.text
    assert r.json()["started"] and r.json()["quote"]["items"][0]["count"] == 3
    run_quote_jobs(person, r.json()["quote"]["id"])
    v = next(x for x in person.client.get(f"/api/projects/{sc.project_id}/voices").json() if x["id"] == v["id"])
    assert v["state"] == "designing" and len(v["candidates"]) == 3 and v["model_id"] == "mock:audio"
    r = person.client.post(f"/api/voices/{v['id']}/keep", json={"media_id": v["candidates"][1]["media_id"]})
    assert r.status_code == 200, r.text
    return r.json()


# --- 6.1 voices and lines ------------------------------------------------------------------------

def test_design_keep_then_a_line_cloned_from_the_reference(person, s):
    approve_breakdown(person, s)
    v1 = designed_and_kept(person, s, s.nell_id)
    assert v1["state"] == "kept" and v1["n"] == 1 and v1["reference_media_id"] == v1["candidates"][1]["media_id"]
    lines = person.client.post(f"/api/projects/{s.project_id}/voice-lines/seed").json()
    line = next(x for x in lines if x["beat_key"] == "12B")
    assert line["character_asset_id"] == s.nell_id and line["text"] == "Hold the light still."
    assert line["direction"] == "whispering" and line["scene_key"] == "12"
    fired = []
    listener = events.on_output_completed(lambda kind, i: fired.append((kind, str(i))))
    try:
        r = person.client.post(f"/api/voice-lines/{line['id']}/generate/quote")
        assert r.status_code == 201, r.text
        run_quote_jobs(person, r.json()["quote"]["id"])
    finally:
        events.off_output_completed(listener)
    clips = person.client.get(f"/api/projects/{s.project_id}/audio-clips", params={"line_id": line["id"]}).json()
    assert len(clips) == 1
    clip = clips[0]
    assert clip["state"] == "ready" and clip["kind"] == "voice" and clip["media_id"] and clip["voice_id"] == v1["id"]
    assert clip["settings"]["voice_version"] == 1 and clip["settings"]["reference_media_id"] == v1["reference_media_id"]
    assert clip["settings"]["direction"] == "whispering" and clip["prompt_sent"] == "Hold the light still."
    assert clip["placement"] == {"scene_key": "12", "beat_key": "12B", "shot_id": s.shot_id, "offset_s": 0.0}
    assert ("audio_clip", clip["id"]) in fired
    with tenant_session(person.company_id) as db:
        run = db.get(GenerationRun, uuid.UUID(clip["run_id"]))
        assert run.request["operation"] == "audio.voice_clone"
        assert run.request["references"][0]["role"] == "voice"
        assert run.request["references"][0]["media_id"] == v1["reference_media_id"]
        assert run.request["params"]["direction"] == "whispering"

    # a second version supersedes the first; new lines record version 2
    v2 = designed_and_kept(person, s, s.nell_id)
    assert v2["n"] == 2
    states = {v["n"]: v["state"] for v in person.client.get(f"/api/projects/{s.project_id}/voices",
                                                            params={"character_asset_id": s.nell_id}).json()}
    assert states == {1: "superseded", 2: "kept"}
    r = person.client.post(f"/api/voice-lines/{line['id']}/generate/quote")
    run_quote_jobs(person, r.json()["quote"]["id"])
    clips = person.client.get(f"/api/projects/{s.project_id}/audio-clips", params={"line_id": line["id"]}).json()
    assert [c["settings"]["voice_version"] for c in clips] == [1, 2]
    r = person.client.post(f"/api/audio-clips/{clips[1]['id']}/choose")
    assert r.status_code == 200 and r.json()["chosen"]


def test_seeding_finds_speakers_and_does_not_duplicate(person, s):
    approve_breakdown(person, s)
    lines = person.client.post(f"/api/projects/{s.project_id}/voice-lines/seed").json()
    by_beat = {x["beat_key"]: x for x in lines}
    assert set(by_beat) == {"3A", "4A", "12B"}  # the three spoken beats; 3B says nothing
    assert by_beat["3A"]["character_asset_id"] == bram_id(person, s)  # the beat's single character
    assert by_beat["4A"]["character_asset_id"] is None  # two people in the beat: the maker decides
    assert [x["beat_key"] for x in lines] == ["3A", "4A", "12B"]  # film order
    assert person.client.post(f"/api/projects/{s.project_id}/voice-lines/seed").json() == []
    r = person.client.patch(f"/api/voice-lines/{by_beat['4A']['id']}",
                            json={"character_asset_id": s.nell_id, "direction": "afraid"})
    assert r.status_code == 200 and r.json()["character_asset_id"] == s.nell_id
    r = person.client.post(f"/api/voice-lines/{by_beat['4A']['id']}/generate/quote")
    assert r.status_code == 409 and r.json()["error"] == "no_voice" and "Nell" in r.json()["detail"]
    r = person.client.post(f"/api/voice-lines/{by_beat['12B']['id']}/generate/quote")
    assert r.status_code == 409 and r.json()["error"] == "no_voice"


def test_seeding_needs_an_approved_breakdown(person, s):
    r = person.client.post(f"/api/projects/{s.project_id}/voice-lines/seed")
    assert r.status_code == 409 and r.json()["error"] == "breakdown_not_approved"


# --- 6.2 music cues, placement, local template -----------------------------------------------------

def test_cue_spanning_scenes_3_to_4_has_the_summed_length_and_grid_tempo(person, s):
    approve_breakdown(person, s)
    approve_music_card(person, s, [{"cue": "2", "scenes": "3–4", "feel": "rising", "tempo": "90 bpm"},
                                   {"cue": "3", "scenes": "12B", "feel": "held breath", "tempo": "slow"}],
                       [{"cue": "2", "prompt": "low strings rising, 90 bpm"}])
    cues = {c["key"]: c for c in person.client.get(f"/api/projects/{s.project_id}/music-cues").json()}
    assert cues["2"]["scene_keys"] == ["3", "4"]
    assert cues["2"]["seconds"] == pytest.approx(4 + 2.5 + 5)  # 3's planned shots + 4's planned beat
    assert cues["2"]["bpm"] == 90 and cues["2"]["bpm_from"] == "cue sheet"
    assert cues["3"]["seconds"] == pytest.approx(3) and cues["3"]["beat_keys"] == ["12B"]  # shot 12B, default 3 s
    set_grid(person, s, 120)
    cue = next(c for c in person.client.get(f"/api/projects/{s.project_id}/music-cues").json() if c["key"] == "2")
    assert cue["bpm"] == 120 and cue["bpm_from"] == "beat grid"
    r = person.client.post(f"/api/projects/{s.project_id}/music-cues/2/generate/quote")
    assert r.status_code == 201, r.text
    run_quote_jobs(person, r.json()["quote"]["id"])
    clips = person.client.get(f"/api/projects/{s.project_id}/audio-clips", params={"kind": "music"}).json()
    assert len(clips) == 1
    clip = clips[0]
    assert clip["cue_key"] == "2" and clip["state"] == "ready" and clip["settings"]["seconds"] == pytest.approx(11.5)
    assert clip["settings"]["bpm"] == 120 and clip["prompt_sent"] == "low strings rising, 90 bpm"
    assert clip["placement"]["scene_key"] == "3" and clip["placement"]["offset_s"] == 0.0
    assert clip["placement"]["scene_keys"] == ["3", "4"] and clip["placement"]["shot_id"]
    with tenant_session(person.company_id) as db:
        run = db.get(GenerationRun, uuid.UUID(clip["run_id"]))
        assert run.request["operation"] == "audio.music" and run.request["seconds"] == pytest.approx(11.5)
        assert run.request["params"]["bpm"] == 120


def test_music_cues_need_an_approved_music_card(person, s):
    approve_breakdown(person, s)
    r = person.client.get(f"/api/projects/{s.project_id}/music-cues")
    assert r.status_code == 409 and r.json()["error"] == "music_card_not_approved"


@pytest.fixture
def local_comfy(person, s):
    """The workspace's ComfyUI account (nothing runs here: quotes only)."""
    with tenant_session(person.company_id) as db:
        db.add(ProviderAccount(company_id=uuid.UUID(person.company_id), provider_id="comfyui",
                               config={"base_url": "https://comfy.example.com"}))


def test_a_cue_on_a_local_template_is_quoted_at_zero_cost_with_gpu_time(person, s, local_comfy):
    # generation-core quotes built-in ComfyUI templates only (no built-in voice template exists), so the
    # local-template quote is shown with the built-in ACE-Step music template
    approve_breakdown(person, s)
    approve_music_card(person, s, [{"cue": "2", "scenes": "3-4", "feel": "rising", "tempo": "90 bpm"}],
                       [{"cue": "2", "prompt": "low strings rising"}])
    set_step(person, "music", "comfyui:ace-step-music")
    r = person.client.post(f"/api/projects/{s.project_id}/music-cues/2/generate/quote")
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    assert q["total_usd"] == 0 and q["gpu_seconds"] == pytest.approx(30)
    assert q["items"][0]["model_id"] == "comfyui:ace-step-music"
    if not r.json()["started"]:  # a local template may carry licence warnings to acknowledge
        acks = [f"{w['model_id']}:{w['code']}" for w in q["warnings"]]
        a = person.client.post(f"/api/quotes/{q['id']}/accept", json={"acknowledged": acks})
        assert a.status_code == 200, a.text
    clip = person.client.get(f"/api/projects/{s.project_id}/audio-clips", params={"cue_key": "2"}).json()[0]
    assert clip["model_id"] == "comfyui:ace-step-music" and clip["provider_id"] == "comfyui"
    assert clip["settings"]["model_label"] == "ACE-Step music (local)"
    assert "ace-step-music" in clip["settings"]["model_notes"]
    assert jobs_of_quote(person, q["id"])  # queued for the local GPU


def test_audio_routes_need_audio_edit(person, s):
    from peoplehelpers import new_member, uid
    reviewer = new_member(person, "reviewer", "Rae Reviewer")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(reviewer), "role": "reviewer"}).status_code in (200, 201, 409)
    r = reviewer.client.post(f"/api/projects/{s.project_id}/voices",
                             json={"character_asset_id": s.nell_id, "description": "low"})
    assert r.status_code == 403 and r.json()["permission"] == "audio.edit"


# --- lost updates (raweb): a poll never overwrites what the worker stored --------------------------------

def line_clip_quote(person, sc) -> str:
    approve_breakdown(person, sc)
    designed_and_kept(person, sc, sc.nell_id)
    lines = person.client.post(f"/api/projects/{sc.project_id}/voice-lines/seed").json()
    line = next(x for x in lines if x["beat_key"] == "12B")
    r = person.client.post(f"/api/voice-lines/{line['id']}/generate/quote")
    assert r.status_code == 201, r.text
    return r.json()["quote"]["id"]


def test_a_poll_racing_the_worker_never_overwrites_a_stored_clip(person, s):
    from types import SimpleNamespace

    from studio.takes import sound
    from studio.takes.models import AudioClip
    from videotakehelpers import poll_racing_the_worker
    [(job_id, _, _)] = jobs_of_quote(person, line_clip_quote(person, s))
    with tenant_session(person.company_id) as db:
        cid = uuid.UUID(db.execute(text("select input->'target'->>'clip_id' from jobs where id = :j"),
                                   {"j": job_id}).scalar())
        wav = media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), b"not-really-audio")

    def poll(db):
        c = db.get(AudioClip, cid)
        sound.sync_clips(db, [c])
        return {"state": c.state}
    seen = poll_racing_the_worker(
        person, job_id, lambda w: sound.on_stored_clip(w, {"clip_id": str(cid)}, SimpleNamespace(id=None), [wav]),
        poll)
    assert seen["state"] == "ready"
    with tenant_session(person.company_id) as db:
        c = db.get(AudioClip, cid)
        assert (c.state, c.media_id) == ("ready", wav)
    clear_queue()


def test_a_clip_left_running_is_healed_when_its_job_succeeded(person, s):
    from studio.db import owner_engine
    run_quote_jobs(person, line_clip_quote(person, s))
    [clip] = person.client.get(f"/api/projects/{s.project_id}/audio-clips").json()
    assert clip["state"] == "ready"
    with owner_engine().begin() as c:  # what the lost update left behind, with the media link lost too
        c.execute(text("update audio_clips set state = 'running', media_id = null where id = :i"), {"i": clip["id"]})
    [healed] = person.client.get(f"/api/projects/{s.project_id}/audio-clips").json()
    assert healed["state"] == "ready" and healed["media_id"] == clip["media_id"]


# --- what a client sees -----------------------------------------------------------------------------

GUEST_VOICE = {"id", "character_asset_id", "n", "reference_media_id", "candidates", "state", "created_at"}
GUEST_CLIP = {"id", "kind", "voice_id", "line_id", "cue_key", "media_id", "duration_s", "placement", "chosen",
              "state", "created_at"}


def filled(d: dict) -> set:
    """The fields a guest answer actually carries (blanked ones are empty)."""
    return {k for k, v in d.items() if v not in (None, "", {}, [])}


def test_a_client_sees_shared_voices_and_clips_without_quote_or_lineage(person, s):
    from peoplehelpers import new_member, uid
    run_quote_jobs(person, line_clip_quote(person, s))
    [voice] = person.client.get(f"/api/projects/{s.project_id}/voices").json()
    [clip] = person.client.get(f"/api/projects/{s.project_id}/audio-clips").json()
    assert clip["prompt_sent"] and clip["model_id"] and clip["quote_id"] and clip["run_id"]  # the team sees all
    assert voice["model_id"] and voice["description"] and voice["candidates"][0]["run_id"]

    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert client.client.get(f"/api/projects/{s.project_id}/voices").json() == []  # nothing shared yet
    assert client.client.get(f"/api/projects/{s.project_id}/audio-clips").json() == []
    r = person.client.post(f"/api/projects/{s.project_id}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "voice", "item_id": voice["id"]},
                                          {"item_type": "audio_clip", "item_id": clip["id"]}]})
    assert r.status_code == 201, r.text

    [gv] = client.client.get(f"/api/projects/{s.project_id}/voices").json()
    assert filled(gv) <= GUEST_VOICE, filled(gv) - GUEST_VOICE
    assert all(set(c) == {"media_id", "n"} for c in gv["candidates"])
    assert [c["media_id"] for c in gv["candidates"]] == [c["media_id"] for c in voice["candidates"]]
    assert gv["reference_media_id"] == voice["reference_media_id"]

    [gc] = client.client.get(f"/api/projects/{s.project_id}/audio-clips").json()
    assert filled(gc) <= GUEST_CLIP, filled(gc) - GUEST_CLIP
    assert gc["media_id"] == clip["media_id"] and gc["placement"] == clip["placement"]
