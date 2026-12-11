# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group 3 (batch edit) and group 5 (region edit) with the mock provider.

Batch edit: one quote for five keyframes, one job each with the "change only / keep everything else"
wording, edits stored as child keyframes; one forced failure keeps four results and its own error, and its
retry quotes that one image alone. Region edit: offered from the region edit model's flags, disabled with a
reason when no model can edit part of a clip, and a quote that makes a derived take with the mask, range
and instruction in its lineage."""
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import jobs_of_quote
from genshothelpers import media, pass_gate_d, picture, scene_12b
from jobhelpers import clear_queue
from studio.db import owner_engine, tenant_session
from studio.generation import presets
from studio.generation.models import GenerationRun, Keyframe
from studio.generation.providers import registry
from studio.generation.providers.contract import ModelSpec
from studio.generation.providers.mock import MockProvider
from takesfixtures import make_clip, needs_ffmpeg
from videotakehelpers import (gate, keyframe, pair_with_clips, run_quote_jobs, set_shot, set_step, set_video_models,
                              take)


@pytest.fixture
def s(person):
    clear_queue()
    registry.reset()
    presets.sync()
    set_video_models(person)
    set_step(person, "image_edit", "mock:image")
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    gate(person, sc.project_id, False)
    yield sc
    registry.reset()


# --- 3.1 batch edit ---------------------------------------------------------------------------------

def five_keyframes(person, s) -> list[str]:
    return [keyframe(person, s.project_id, s.shot_id, n=i + 1, seed=200 + i, choose=i == 0) for i in range(5)]


def test_five_items_one_forced_failure_keeps_four_and_its_error_and_retry_quotes_one(person, s):
    ks = five_keyframes(person, s)
    instruction = "add the Viola logo on the jacket's left chest"
    r = person.client.post(f"/api/projects/{s.project_id}/batch-edits/quote",
                           json={"keyframe_ids": ks, "instruction": instruction})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["quote"]["run_count"] == 5 and body["quote"]["items"][0]["count"] == 5
    assert body["quote"]["items"][0]["operation"] == "image.edit"
    assert body["batch"]["prompt_sent"] == (
        "Change only: add the Viola logo on the jacket's left chest. Keep everything else exactly as in the "
        "source image: people, faces, outfits, framing and light.")
    jobs = jobs_of_quote(person, body["quote"]["id"])
    assert len(jobs) == 5  # free mock quote: accepted at once, one job per keyframe
    # force the third item to fail at the provider (its job's request, not the stored lineage)
    third = sorted(jobs, key=lambda j: str(j[0]))[2]
    with owner_engine().begin() as c:
        # a charged refusal is final (an uncharged one is retried by the worker)
        c.execute(text("update jobs set input = jsonb_set(input, '{request,params}', (input->'request'->'params') "
                       "|| '{\"mock_fail\": \"content policy: logo not allowed\", \"mock_charged\": true}') "
                       "where id = :j"), {"j": third[0]})
    run_quote_jobs(person, body["quote"]["id"])
    b = person.client.get(f"/api/batch-edits/{body['batch']['id']}").json()
    assert b["item_count"] == 5 and b["done"] == 4 and b["failed"] == 1
    assert [i["original"]["id"] for i in b["items"]] == ks  # in the order selected
    failed = [i for i in b["items"] if i["edit"]["state"] == "failed"]
    assert len(failed) == 1 and failed[0]["edit"]["error"] == "content policy: logo not allowed"
    for i in b["items"]:
        assert i["edit"]["relation"] == "edit" and i["edit"]["parent_id"] == i["original"]["id"]
        assert i["original"]["state"] == "ready"  # originals untouched
    ok = next(i for i in b["items"] if i["edit"]["state"] == "ready")
    lin = person.client.get(f"/api/keyframes/{ok['edit']['id']}").json()
    assert lin["prompt_typed"] == instruction and lin["prompt_sent"] == b["prompt_sent"]
    assert lin["references"][0]["role"] == "source" and lin["references"][0]["keyframe_id"] == ok["original"]["id"]
    with tenant_session(person.company_id) as db:
        run = db.get(GenerationRun, uuid.UUID(lin["run_id"]))
        assert run.request["operation"] == "image.edit" and run.request["prompt"] == b["prompt_sent"]
        assert db.scalar(text("select count(*) from keyframes where batch_edit_id = :b"),
                         {"b": body["batch"]["id"]}) == 5
    # the shot's versions still include every original
    versions = {k["id"] for k in person.client.get(f"/api/shots/{s.shot_id}/keyframes").json()}
    assert set(ks) <= versions

    bad = person.client.post(f"/api/batch-edits/{body['batch']['id']}/retry/quote",
                             json={"keyframe_id": ok["edit"]["id"]})
    assert bad.status_code == 409 and bad.json()["error"] == "not_retryable"
    r = person.client.post(f"/api/batch-edits/{body['batch']['id']}/retry/quote",
                           json={"keyframe_id": failed[0]["edit"]["id"]})
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    assert q["run_count"] == 1 and q["items"][0]["count"] == 1 and q["retry_of"]
    run_quote_jobs(person, q["id"])
    b = person.client.get(f"/api/batch-edits/{body['batch']['id']}").json()
    assert b["done"] == 5 and b["failed"] == 0
    assert {i["edit"]["id"] for i in b["items"]} >= {failed[0]["edit"]["id"]}  # the same edit row ran again


def test_batch_of_one_and_paid_batch_waits(person, s):
    k = keyframe(person, s.project_id, s.shot_id)
    set_step(person, "image_edit", "mock:image", {"mock_price_usd": 0.04})
    r = person.client.post(f"/api/projects/{s.project_id}/batch-edits/quote",
                           json={"keyframe_ids": [k], "instruction": "outfit B"})
    assert r.status_code == 201, r.text
    assert r.json()["batch"]["item_count"] == 1 and r.json()["started"] is False
    assert r.json()["quote"]["total_usd"] == pytest.approx(0.04)
    assert jobs_of_quote(person, r.json()["quote"]["id"]) == []


def test_batch_refuses_unready_and_foreign_keyframes(person, s, other):
    k = keyframe(person, s.project_id, s.shot_id)
    with tenant_session(person.company_id) as db:
        db.execute(text("update keyframes set state = 'queued' where id = :k"), {"k": k})
    r = person.client.post(f"/api/projects/{s.project_id}/batch-edits/quote",
                           json={"keyframe_ids": [k], "instruction": "outfit B"})
    assert r.status_code == 409 and r.json()["error"] == "keyframe_not_ready"
    r = person.client.post(f"/api/projects/{s.project_id}/batch-edits/quote",
                           json={"keyframe_ids": [str(uuid.uuid4())], "instruction": "outfit B"})
    assert r.status_code == 404
    other_pid = other.project("Elsewhere")["id"]
    r = other.client.post(f"/api/projects/{other_pid}/batch-edits/quote",
                          json={"keyframe_ids": [k], "instruction": "outfit B"})
    assert r.status_code == 404


# --- 5.1 region edit --------------------------------------------------------------------------------

class NoRangeProvider(MockProvider):
    """A video model that can mask an area but not edit a time range."""
    id = "norange"
    label = "Area-only video edits (test)"

    def models(self):
        return [ModelSpec(model_id="norange:video", label="Area-only edit", kind="video",
                          operations=["video.region_edit"], max_refs=1,
                          region_edit={"mask": True, "time_range": False, "max_range_s": None})]


@pytest.fixture
def norange(monkeypatch):
    entries = registry.entries()
    e = registry.ProviderEntry("norange", "test", None, "tests:NoRangeProvider", provider=NoRangeProvider())
    monkeypatch.setitem(entries, "norange", e)
    return e


@pytest.fixture
def ready_take(person, s, tmp_path):
    clip = make_clip(tmp_path / "t.mp4", seconds=4.0, fps=30)
    kid = keyframe(person, s.project_id, s.shot_id)
    _pid, (a, _b) = pair_with_clips(person, s.project_id, s.shot_id, kid, [clip, clip])
    return a


def mask(person, s) -> str:
    with tenant_session(person.company_id) as db:
        return str(media(db, uuid.UUID(person.company_id), uuid.UUID(s.project_id), picture(77), "mask.png"))


@needs_ffmpeg
def test_region_edit_with_a_time_range_model_makes_a_derived_take(person, s, ready_take):
    set_step(person, "video_region_edit", "mock:video-region")
    a = person.client.get(f"/api/takes/{ready_take}/region-edit", params={"time_range": True}).json()
    assert a["available"] is True and a["flags"]["time_range"] is True and a["reason"] is None
    m = mask(person, s)
    r = person.client.post(f"/api/takes/{ready_take}/region-edit/quote",
                           json={"instruction": "five fingers, gloved", "mask_media_id": m, "t0": 1.0, "t1": 1.6})
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    assert q["run_count"] == 1 and q["items"][0]["operation"] == "video.region_edit"
    run_quote_jobs(person, q["id"])
    with tenant_session(person.company_id) as db:
        new = db.scalar(text("select id from takes where parent_take_id = :p and relation = 'region_edit'"),
                        {"p": ready_take})
        run = db.scalar(text("select request from generation_runs where quote_id = :q"), {"q": q["id"]})
    assert new is not None
    t = take(person, new)
    assert t.state == "ready" and t.parent_take_id == uuid.UUID(ready_take) and t.pair_id is None
    assert t.ops["region"] == {"instruction": "five fingers, gloved", "mask_media_id": m, "t0": 1.0, "t1": 1.6}
    assert t.keyframe_id == take(person, ready_take).keyframe_id and t.model_id == "mock:video-region"
    assert run["mask"]["media_id"] == m and run["params"]["t0"] == 1.0 and run["params"]["t1"] == 1.6
    assert run["references"][0]["role"] == "source_video"
    src = take(person, ready_take)
    assert src.state == "ready" and src.ops == {}
    st = person.client.get(f"/api/shots/{s.shot_id}/takes").json()
    rels = [x["relation"] for x in st["takes"]]
    assert rels.index("region_edit") > rels.index("pair")  # listed after the original
    lin = person.client.get(f"/api/takes/{ready_take}").json()
    assert str(new) in {x["id"] for x in lin["later"]}


@needs_ffmpeg
def test_region_edit_disabled_with_reason_when_no_model_can_edit_a_time_range(person, s, ready_take, norange,
                                                                              monkeypatch):
    mock_entry = registry.entries()["mock"]
    base_models = mock_entry.provider.models
    monkeypatch.setattr(mock_entry.provider, "models",
                        lambda: [m for m in base_models() if m.model_id != "mock:video-region"])
    a = person.client.get(f"/api/takes/{ready_take}/region-edit", params={"time_range": True}).json()
    assert a["available"] is False and a["reason"] == "No model here can edit part of a clip."
    set_step(person, "video_region_edit", "norange:video")
    a = person.client.get(f"/api/takes/{ready_take}/region-edit", params={"time_range": True}).json()
    assert a["available"] is False and a["reason"] == "No model here can edit part of a clip."
    assert person.client.get(f"/api/takes/{ready_take}/region-edit",
                             params={"mask": True}).json()["available"] is True
    r = person.client.post(f"/api/takes/{ready_take}/region-edit/quote",
                           json={"instruction": "steady the lamp", "t0": 1.0, "t1": 1.6})
    assert r.status_code == 409 and r.json()["error"] == "region_edit_unavailable"
    assert r.json()["detail"] == "No model here can edit part of a clip."


@needs_ffmpeg
def test_region_edit_names_a_capable_model_and_checks_the_range(person, s, ready_take, norange):
    set_step(person, "video_region_edit", "norange:video")
    a = person.client.get(f"/api/takes/{ready_take}/region-edit", params={"time_range": True}).json()
    assert a["available"] is False and "Mock video region edit" in a["reason"]
    set_step(person, "video_region_edit", "mock:video-region")
    for body in ({"instruction": "x", "t0": 1.0, "t1": 7.0}, {"instruction": "x", "t0": 2.0, "t1": 1.0},
                 {"instruction": "x"}, {"instruction": "x", "t0": 1.0}):
        r = person.client.post(f"/api/takes/{ready_take}/region-edit/quote", json=body)
        assert r.status_code == 422, (body, r.text)
    with tenant_session(person.company_id) as db:
        assert db.scalar(text("select count(*) from takes where relation = 'region_edit'")) == 0
        assert db.get(Keyframe, take(person, ready_take).keyframe_id) is not None
        assert db.scalar(text("select count(*) from generation_runs where operation = 'video.region_edit'")) == 0


def test_a_client_sees_batch_items_only_for_shots_shared_with_them(person, s):
    from peoplehelpers import new_member, uid
    ks = five_keyframes(person, s)[:2]
    b = person.client.post(f"/api/projects/{s.project_id}/batch-edits/quote",
                           json={"keyframe_ids": ks, "instruction": "outfit B"}).json()["batch"]
    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{s.project_id}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    seen = client.client.get(f"/api/batch-edits/{b['id']}").json()
    assert seen["items"] == [] and seen["item_count"] == 0
    r = person.client.post(f"/api/projects/{s.project_id}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "shot", "item_id": s.shot_id}]})
    assert r.status_code == 201, r.text
    seen = client.client.get(f"/api/batch-edits/{b['id']}").json()
    assert [i["original"]["id"] for i in seen["items"]] == ks
