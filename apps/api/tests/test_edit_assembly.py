# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 5.1-5.3: assembly in shot-list order (planned length capped by the take, A/B selects
split at the marked point, missing shots), beat snapping with off-beat cuts, music placement, and
re-assembly that inserts new approvals without touching trims."""
import uuid
from decimal import Decimal

from sqlalchemy import text

from editfixtures import approve, pair, shot, take
from jobhelpers import clear_queue
from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.edit.assembly import Piece, Shot, snap_cuts
from test_edit_timeline import dummy_media


def set_seconds(shot_id: str, seconds: float) -> None:
    with owner_engine().begin() as c:
        c.execute(text("update shots set seconds = :s where id = :i"), {"s": seconds, "i": shot_id})


class Film:
    def __init__(self, person):
        self.p = person
        self.project = person.project("Assembly")["id"]
        self.shots: dict[str, str] = {}

    def shot(self, code: str, seconds: float) -> str:
        sid = shot(self.p, self.project, code, len(self.shots))
        set_seconds(sid, seconds)
        self.shots[code] = sid
        return sid

    def approved_take(self, code: str, seconds: float, n: int = 1) -> str:
        tid = take(self.p, self.project, self.shots[code], dummy_media(self.p, self.project), seconds=seconds, n=n)
        approve(self.p, self.project, tid)
        return tid

    def assemble(self, **body) -> dict:
        r = self.p.client.post(f"/api/projects/{self.project}/timeline/assemble", json=body)
        assert r.status_code == 201, r.text
        clear_queue()  # proxies queued by the save
        return r.json()

    def edit(self, base: int, *ops) -> dict:
        tid = self.p.client.get(f"/api/projects/{self.project}/timeline").json()["id"]
        r = self.p.client.post(f"/api/timelines/{tid}/edits", json={"base_version": base, "ops": list(ops)})
        assert r.status_code == 201, r.text
        return r.json()


def v1(t: dict) -> list[dict]:
    return sorted(t["doc"]["tracks"][0]["clips"], key=lambda c: c["at"])


def test_first_assembly_in_shot_order_with_ab_split_and_missing(person):
    f = Film(person)
    f.shot("10A", 2.0)
    f.shot("11B", 3.0)
    f.shot("12C", 5.0)
    f.shot("13A", 5.0)
    a = f.approved_take("10A", 4.0)  # capped by the planned 2 s
    # 12C: an A/B pair kept as take A to 1.2 s and take B after it
    pid = pair(person, f.project, f.shots["12C"], "selects")
    ta = take(person, f.project, f.shots["12C"], dummy_media(person, f.project), seconds=3, slot="A", pair_id=pid)
    tb = take(person, f.project, f.shots["12C"], dummy_media(person, f.project), seconds=3, slot="B", pair_id=pid,
              n=2)
    sel = take(person, f.project, f.shots["12C"], None, seconds=3.0, n=3, relation="selects", pair_id=pid,
               ops={"op": "selects", "total_s": 3.0, "selects": [
                   {"take_id": ta, "slot": "A", "in_s": 0.0, "out_s": 1.2},
                   {"take_id": tb, "slot": "B", "in_s": 1.2, "out_s": 3.0}]})
    with owner_engine().begin() as c:  # the selects take has its own rendered file
        c.execute(text("update takes set media_id = :m where id = :i"), {"m": dummy_media(person, f.project),
                                                                         "i": sel})
    approve(person, f.project, sel)
    e = f.approved_take("13A", 1.5)  # shorter than planned: keeps its own length
    out = f.assemble()
    clips = v1(out["timeline"])
    assert [(c["id"], c["at"], c["src_in"], c["src_out"]) for c in clips] == [
        ("10A", 0, 0, 48), ("12C.A", 48, 0, 29), ("12C.B", 77, 29, 72), ("13A", 120, 0, 36)]
    assert clips[0]["source"]["take_id"] == a and clips[3]["source"]["take_id"] == e
    assert clips[1]["source"]["take_id"] == ta and clips[2]["source"]["take_id"] == tb
    assert {c["shot_id"] for c in clips[1:3]} == {f.shots["12C"]}
    assert [m["code"] for m in out["missing"]] == ["11B"]
    assert out["added"] == ["10A", "12C", "13A"] and out["timeline"]["version"] == 1
    assert out["timeline"]["via"] == "assembly" and out["off_beat"] == []
    acts = person.client.get(f"/api/projects/{f.project}/activity").json()
    rows = acts["items"] if isinstance(acts, dict) else acts
    assert any(r.get("verb") == "assembled" for r in rows)


def test_only_timeline_editors_assemble(person):
    f = Film(person)
    reviewer = new_member(person, "reviewer", "Rhea")
    r = reviewer.client.post(f"/api/projects/{f.project}/timeline/assemble", json={})
    assert r.status_code == 403 and r.json()["permission"] == "timeline.edit"


def grid(person, project_id: str, bpm: float = 120.0, seconds: float = 30.0, offset: float = 0.0) -> str:
    from studio.preproduction.models import MusicTrack
    media = dummy_media(person, project_id)
    beat = 60.0 / bpm
    beats = [round(i * beat, 4) for i in range(int(seconds / beat))]
    with tenant_session(person.company_id) as db:
        t = MusicTrack(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project_id),
                       media_id=uuid.UUID(media), title="Song", state="ready", tempo_bpm=Decimal(str(bpm)),
                       time_signature="4/4", beats=beats, downbeats=beats[::4], bar_count=len(beats) // 4,
                       duration_s=Decimal(str(seconds)))
        db.add(t)
        db.flush()
        tid = str(t.id)
    with owner_engine().begin() as c:
        c.execute(text("update projects set beat_grid_track_id = :t, beat_offset_s = :o where id = :p"),
                  {"t": tid, "o": offset, "p": project_id})
    return media


def test_cuts_snap_to_downbeats_at_120_bpm_and_short_sources_stay_off_beat(person):
    f = Film(person)
    for code, planned in (("1", 1.9), ("2", 2.1), ("3", 2.0), ("4", 2.0)):
        f.shot(code, planned)
    f.approved_take("1", 4.0)   # cut at 46 -> downbeat 48 (lengthened by 2)
    f.approved_take("2", 4.0)   # 48 + 50 = 98 -> 96 (shortened by 2)
    f.approved_take("3", 1.9)   # 96 + 46 = 142 -> 144 needs 2 frames past the take's end: off-beat
    f.approved_take("4", 4.0)
    song = grid(person, f.project)  # downbeats every 2 s = 48 frames
    out = f.assemble(tolerance_frames=6)  # 0.25 s
    cuts = [c["at"] + c["src_out"] - c["src_in"] for c in v1(out["timeline"])]
    assert cuts[:3] == [48, 96, 142]
    assert [(o["code"], o["cut_frame"], o["downbeat_frame"], o["needed_frames"]) for o in out["off_beat"]] == [
        ("3", 142, 144, 2)]
    assert out["snapped"] == 2
    music = out["timeline"]["doc"]["tracks"][2]["clips"]
    assert len(music) == 1 and music[0]["at"] == 0 and music[0]["source"] == {"type": "asset", "asset_id": song}
    assert music[0]["src_out"] - music[0]["src_in"] == out["timeline"]["length_frames"]


def test_snap_cuts_leaves_cuts_beyond_tolerance_alone():
    def s(code, n, max_src):
        return Shot(code, code, [Piece({"type": "take", "take_id": code}, 0, n, max_src)])
    shots, off = snap_cuts([s("a", 40, 100), s("b", 40, 100)], [48, 96], tolerance=6)
    assert [x.length for x in shots] == [40, 40] and off == []  # 8 frames away: not within 6
    shots, off = snap_cuts([s("a", 46, 100), s("b", 40, 100)], [48], tolerance=6)
    assert [x.length for x in shots] == [48, 40]  # the last cut of the film is not a cut


def test_reassembly_inserts_new_approval_with_ripple_and_keeps_trims(person):
    f = Film(person)
    f.shot("10A", 2.0)
    f.shot("11B", 2.0)
    f.shot("12C", 2.0)
    f.approved_take("10A", 4.0)
    f.approved_take("12C", 4.0)
    first = f.assemble()
    assert [c["id"] for c in v1(first["timeline"])] == ["10A", "12C"]
    trimmed = f.edit(1, {"op": "trim", "clip": "10A", "src_out": 40, "ripple": True})  # the editor trims 10A
    assert [(c["id"], c["at"], c["src_out"]) for c in v1(trimmed)] == [("10A", 0, 40), ("12C", 40, 48)]
    f.approved_take("11B", 4.0)
    again = f.assemble()
    assert [(c["id"], c["at"], c["src_in"], c["src_out"]) for c in v1(again["timeline"])] == [
        ("10A", 0, 0, 40), ("11B", 40, 0, 48), ("12C", 88, 0, 48)]
    assert again["added"] == ["11B"] and again["timeline"]["version"] == 3 and again["missing"] == []
    # nothing new: no new version
    same = f.assemble()
    assert same["changed"] is False and same["timeline"]["version"] == 3
