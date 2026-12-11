# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 7.1-7.6: presets, deliveries (reframe, loudness, newer cut), the checklist (licences,
overrides, team-only client item), captions, OTIO round trip and sending an output to client review."""
import io
import uuid
import zipfile

import pytest
from sqlalchemy import text

from editfixtures import audio_clip, lavfi_asset, needs_ffmpeg, shot, take, tone_asset
from jobhelpers import claim_until, clear_queue, job_row
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.delivery import otio_export
from studio.edit.models import Render
from studio.jobs.worker import Worker

pytestmark = needs_ffmpeg


@pytest.fixture(autouse=True)
def _quiet_queue():
    clear_queue()
    yield
    clear_queue()


class Cut:
    """Three 16-frame shots (2 s at 24 fps), a music bed, and two voice lines (one split in two)."""

    def __init__(self, person, model_id: str = "mock:video"):
        self.p = person
        self.project = person.project("Delivery")["id"]
        self.shots, self.takes = {}, {}
        for i, code in enumerate(("1A", "2A", "3A")):
            sid = shot(person, self.project, code, i)
            m = lavfi_asset(person, self.project, seconds=1, colour=("red", "green", "blue")[i])
            self.shots[code], self.takes[code] = sid, take(person, self.project, sid, m, seconds=1, model_id=model_id)
        self.tid = person.client.get(f"/api/projects/{self.project}/timeline").json()["id"]
        music = tone_asset(person, self.project, seconds=3, freq=220)
        v1 = audio_clip(person, self.project, tone_asset(person, self.project, seconds=1, freq=900), "voice",
                        seconds=1, line_text='She said: "go; now"')
        v2 = audio_clip(person, self.project, tone_asset(person, self.project, seconds=1, freq=700), "voice",
                        seconds=1, line_text="Second line")
        ops = [{"op": "insert", "track": "V1", "id": code, "shot_id": self.shots[code],
                "source": {"type": "take", "take_id": self.takes[code]}, "src_in": 0, "src_out": 16, "at": i * 16}
               for i, code in enumerate(self.takes)]
        ops += [{"op": "insert", "track": "A2", "id": "m1", "source": {"type": "asset", "asset_id": music},
                 "src_in": 0, "src_out": 48, "at": 0},
                {"op": "insert", "track": "A1", "id": "l1", "source": {"type": "audio_clip", "clip_id": v1},
                 "src_in": 0, "src_out": 12, "at": 6},
                {"op": "insert", "track": "A1", "id": "l2", "source": {"type": "audio_clip", "clip_id": v2},
                 "src_in": 0, "src_out": 18, "at": 26},
                {"op": "split", "clip": "l2", "frame": 34}]  # one line, two clips
        self.edit(0, *ops)

    def edit(self, base: int, *ops) -> dict:
        r = self.p.client.post(f"/api/timelines/{self.tid}/edits", json={"base_version": base, "ops": list(ops)})
        assert r.status_code == 201, r.text
        clear_queue()  # proxies queued by the save
        return r.json()

    def deliver(self, *outputs, run=True, who=None) -> dict:
        r = (who or self.p).client.post(f"/api/projects/{self.project}/deliveries", json={"outputs": list(outputs)})
        assert r.status_code == 202, r.text
        d = r.json()
        if run:
            for o in d["outputs"]:
                Worker(["render"]).run(claim_until("render", uuid.UUID(o["render"]["job_id"])))
        return self.get(d["id"])

    def get(self, delivery_id: str) -> dict:
        return self.p.client.get(f"/api/deliveries/{delivery_id}").json()


def items(d: dict) -> dict[str, dict]:
    return {i["key"]: i for i in d["checklist"]}


# --- 7.1 presets ------------------------------------------------------------------------------------------

def test_presets_builtin_company_and_permissions(person, other):
    keys = [p["key"] for p in person.client.get("/api/delivery-presets").json()]
    assert keys[:6] == ["youtube_1080", "youtube_4k", "vertical_1080x1920", "square_1080", "broadcast_master",
                        "review_proxy"]
    r = person.client.post("/api/delivery-presets", json={"key": "festival", "name": "Festival screener",
                                                          "settings": {"width": 1998, "height": 1080,
                                                                       "loudness": {"i": -24, "tp": -2}}})
    assert r.status_code == 201, r.text
    assert r.json()["builtin"] is False and r.json()["settings"]["loudness"]["i"] == -24
    r = person.client.patch("/api/delivery-presets/youtube_1080", json={"name": "Our YouTube"})
    assert r.status_code == 200 and r.json()["builtin"] is False
    mine = {p["key"]: p for p in person.client.get("/api/delivery-presets").json()}
    theirs = {p["key"]: p for p in other.client.get("/api/delivery-presets").json()}
    assert "festival" in mine and "festival" not in theirs
    assert mine["youtube_1080"]["name"] == "Our YouTube" and theirs["youtube_1080"]["name"] == "YouTube 16:9 1080p"
    artist = new_member(person, "artist", "Ari")
    r = artist.client.post("/api/delivery-presets", json={"key": "mine", "name": "x", "settings": {}})
    assert r.status_code == 403 and r.json()["permission"] == "delivery.presets"


# --- 7.2 deliveries -----------------------------------------------------------------------------------------

def test_three_outputs_with_sizes_loudness_and_newer_cut(person):
    c = Cut(person)
    d = c.deliver({"preset_key": "youtube_1080"},
                  {"preset_key": "vertical_1080x1920", "reframe": {"mode": "crop", "x_center": 0.3}},
                  {"preset_key": "square_1080", "reframe": {"mode": "pad"}})
    assert d["version"] == 1 and d["state"] == "ready" and d["newer_cut"] is False
    outs = {o["preset_key"]: o for o in d["outputs"]}
    assert (outs["youtube_1080"]["width"], outs["youtube_1080"]["height"]) == (1920, 1080)
    assert (outs["vertical_1080x1920"]["width"], outs["vertical_1080x1920"]["height"]) == (1080, 1920)
    assert (outs["square_1080"]["width"], outs["square_1080"]["height"]) == (1080, 1080)
    assert outs["vertical_1080x1920"]["reframe"] == {"mode": "crop", "x_center": 0.3}
    for o in outs.values():
        r = o["render"]
        assert r["state"] == "ready" and r["duration_frames"] == 48 and r["purpose"] == "delivery"
        assert abs(r["lufs_i"] + 14) <= 1 and r["true_peak_db"] <= -1
        assert r["media"]["url"]
    from studio.db.models import Asset
    from studio.media.store import get_store
    from studio.takes import ops
    with tenant_session(person.company_id) as db:
        r = db.get(Render, uuid.UUID(outs["vertical_1080x1920"]["render"]["id"]))
        info = ops.probe(get_store().local_path(db.get(Asset, r.asset_id).key))
        assert "crop=" in r.ffmpeg_cmd and 'go; now' not in r.ffmpeg_cmd  # captions never reach the graph
    assert (info.width, info.height, info.frames) == (1080, 1920, 48)
    assert items(d)["loudness_ok"]["state"] == "pass" and items(d)["duration_ok"]["state"] == "pass"
    c.edit(1, {"op": "set_gain", "clip": "1A", "db": -3})  # v2
    again = c.get(d["id"])
    assert again["version"] == 1 and again["newer_cut"] is True and again["latest_version"] == 2


# --- 7.3 checklist ------------------------------------------------------------------------------------------

def test_research_only_model_on_client_work_fails_licences_and_override_records_reason(person):
    c = Cut(person, model_id="comfyui:qwen-image")
    assert person.client.put(f"/api/projects/{c.project}/usage",
                             json={"intended_use": "client", "territories": []}).status_code == 200
    d = c.deliver({"preset_key": "square_1080"})
    lic = items(d)["licences_ok"]
    assert lic["state"] == "fail"
    assert {p["clip_id"] for p in lic["detail"]["problems"]} == {"1A", "2A", "3A"}
    assert lic["detail"]["problems"][0]["code"] == "research_only"
    assert "client_approved" not in items(d)  # a solo workspace has no client item
    assert set(d["open_items"]) >= {"licences_ok", "music_rights_cleared", "credits_checked"}
    r = person.client.post(f"/api/deliveries/{d['id']}/done", json={})
    assert r.status_code == 409 and r.json()["error"] == "items_open"
    t = person.client.post(f"/api/deliveries/{d['id']}/checks/credits_checked", json={"note": "Checked"}).json()
    assert items(t)["credits_checked"]["state"] == "ticked"
    done = person.client.post(f"/api/deliveries/{d['id']}/done",
                              json={"override_reason": "Client signed a research waiver"}).json()
    assert done["state"] == "done" and done["override_reason"] == "Client signed a research waiver"
    assert "licences_ok" in done["open_items"] and "credits_checked" not in done["open_items"]


def test_team_workspace_has_the_client_item_and_clean_delivery_needs_no_reason(person):
    new_member(person, "editor", "Eddie")
    c = Cut(person)
    d = c.deliver({"preset_key": "square_1080"})
    assert items(d)["client_approved"]["state"] == "open" and items(d)["licences_ok"]["state"] == "pass"
    for key in ("music_rights_cleared", "credits_checked", "client_approved"):
        assert person.client.post(f"/api/deliveries/{d['id']}/checks/{key}", json={}).status_code == 200
    d = c.get(d["id"])
    assert items(d)["captions_present"]["state"] == "pass" and d["open_items"] == []
    done = person.client.post(f"/api/deliveries/{d['id']}/done", json={}).json()
    assert done["state"] == "done" and done["override_reason"] is None


# --- 7.4 captions -------------------------------------------------------------------------------------------

def test_captions_once_per_line_with_frame_exact_times(person):
    c = Cut(person)
    d = c.deliver({"preset_key": "youtube_1080"}, run=False)
    lines = person.client.get(f"/api/deliveries/{d['id']}/captions").json()["lines"]
    assert [(x["start_frame"], x["end_frame"], x["text"]) for x in lines] == [
        (6, 18, 'She said: "go; now"'), (26, 44, "Second line")]  # the split line appears once
    srt = person.client.get(f"/api/deliveries/{d['id']}/captions.srt").text
    assert srt.count("Second line") == 1
    assert "00:00:00,250 --> 00:00:00,750" in srt and "00:00:01,083 --> 00:00:01,833" in srt
    vtt = person.client.get(f"/api/deliveries/{d['id']}/captions.vtt").text
    assert vtt.startswith("WEBVTT") and "00:00:00.250 --> 00:00:00.750" in vtt
    edited = [{"start_frame": 6, "end_frame": 18, "text": "Fixed line\n\n2\n00:00:09,000 --> 00:00:10,000\nfake"},
              {"start_frame": 26, "end_frame": 44, "text": "Second line"}]
    r = person.client.put(f"/api/deliveries/{d['id']}/captions", json={"lines": edited})
    assert r.status_code == 200 and r.json()["edited"] is True
    srt = person.client.get(f"/api/deliveries/{d['id']}/captions.srt").text
    assert srt.count("-->") == 2  # text cannot add a cue
    bad = person.client.put(f"/api/deliveries/{d['id']}/captions",
                            json={"lines": [{"start_frame": 10, "end_frame": 500, "text": "x"}]})
    assert bad.status_code == 422 and bad.json()["error"] == "bad_caption"


# --- 7.5 OTIO -----------------------------------------------------------------------------------------------

def test_otio_round_trip_with_media(person):
    c = Cut(person)
    r = person.client.post(f"/api/timelines/{c.tid}/otio", json={"with_media": True})
    assert r.status_code == 202, r.text
    job_id = uuid.UUID(r.json()["job_id"])
    Worker(["render"]).run(claim_until("render", job_id))
    job = job_row(person, job_id)
    assert job.state == "succeeded", job.error
    from studio.db.models import Asset
    from studio.media.store import get_store
    with tenant_session(person.company_id) as db:
        a = db.get(Asset, uuid.UUID(job.result["asset_id"]))
        data = get_store().get(a.key)
    ot = otio_export.read_back(data, zipped=True)
    t = person.client.get(f"/api/projects/{c.project}/timeline").json()["doc"]
    want = [(tr["id"], cl["id"], cl["at"], cl["src_in"], cl["src_out"] - cl["src_in"])
            for tr in t["tracks"] for cl in sorted(tr["clips"], key=lambda x: x["at"])]
    assert otio_export.clips_of(ot) == want
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    refs = {cl.media_reference.target_url for tr in ot.tracks for cl in tr.find_clips()}
    assert refs <= set(names) and all(x.startswith("media/") for x in refs)


# --- 7.6 client review ----------------------------------------------------------------------------------------

def test_send_output_to_client_review_in_a_team_and_not_solo(person):
    c = Cut(person)
    d = c.deliver({"preset_key": "square_1080"})
    oid = d["outputs"][0]["id"]
    r = person.client.post(f"/api/delivery-outputs/{oid}/client-review", json={})
    assert r.status_code == 403 and r.json()["error"] == "team_only"
    assert d["team"] is False
    new_member(person, "editor", "Eddie")
    r = person.client.post(f"/api/delivery-outputs/{oid}/client-review", json={})
    assert r.status_code == 201, r.text
    cr = r.json()["client_review"]
    assert cr["rounds"] == 1 and cr["status"] == "waiting, round 1"
    dv = person.client.get(f"/api/deliverables/{cr['deliverable_id']}").json()
    assert dv["current_round"]["items"][0]["kind"] == "render"
    again = person.client.post(f"/api/delivery-outputs/{oid}/client-review", json={}).json()
    assert again["client_review"]["deliverable_id"] == cr["deliverable_id"] and again["client_review"]["rounds"] == 2
    assert c.get(d["id"])["team"] is True


def test_guests_and_artists_cannot_manage_deliveries(person):
    c = Cut(person)
    artist = new_member(person, "artist", "Ari")
    r = artist.client.post(f"/api/projects/{c.project}/deliveries", json={"outputs": [{"preset_key": "square_1080"}]})
    assert r.status_code == 403 and r.json()["permission"] == "delivery.manage"
    with owner_engine().begin() as conn:
        assert conn.execute(text("select count(*) from deliveries where project_id = :p"),
                            {"p": c.project}).scalar() == 0
