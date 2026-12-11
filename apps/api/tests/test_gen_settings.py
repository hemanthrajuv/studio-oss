# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 5.1 and 5.2: catalogue API, model settings (company, project, band) and licences."""
import uuid

import pytest
from sqlalchemy import text

from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.generation import licences
from studio.generation.providers import registry


@pytest.fixture(autouse=True)
def fresh_registry():
    registry.reset()
    yield
    registry.reset()


def put(client, path, **body):
    return client.put(path, json=body)


# --- 5.1 catalogue and settings ------------------------------------------------------------------

def test_catalogue_lists_availability_reasons_and_licence(person):
    models = {m["model_id"]: m for m in person.client.get("/api/models").json()}
    assert models["mock:image"]["available"] and "keyframe_draft" in models["mock:image"]["steps"]
    qwen = models["comfyui:qwen-image"]
    assert not qwen["available"] and "not configured" in qwen["reason"]
    assert qwen["licence"]["research_only"] and qwen["licence"]["summary"] == "research only"
    assert qwen["licence"]["source"] == "studio"


def test_project_overrides_company(person):
    assert put(person.client, "/api/settings/models", step="keyframe_final", model_id="mock:image").status_code == 200
    a = person.project("A")
    b = person.project("B")
    r = put(person.client, f"/api/projects/{b['id']}/settings/models", step="keyframe_final",
            model_id="mock:image", params={"steps": 30})
    assert r.status_code == 200, r.text
    steps_b = {s["step"]: s for s in r.json()["steps"]}
    assert steps_b["keyframe_final"]["source"] == "project"
    steps_a = {s["step"]: s for s in person.client.get(f"/api/projects/{a['id']}/settings/models").json()["steps"]}
    assert steps_a["keyframe_final"]["model_id"] == "mock:image" and steps_a["keyframe_final"]["source"] == "company"
    entries = person.client.get(f"/api/projects/{b['id']}/activity").json()["items"]
    assert any("keyframe final model" in e["summary"] for e in entries)


def test_resolution_order_and_nothing_chosen(person):
    from studio.generation import model_settings as ms
    p = person.project()
    company, pid = uuid.UUID(person.company_id), uuid.UUID(p["id"])
    with tenant_session(person.company_id) as db:
        with pytest.raises(ms.SettingRefused, match="Choose a model for this step"):
            ms.resolve(db, company, pid, "video_final")
        ms.put(db, company, None, "video_final", None, "mock:video", {}, None)
        assert ms.resolve(db, company, pid, "video_final", "hard").source == "company"
        ms.put(db, company, None, "video_final", "hard", "mock:video", {"tag": "cb"}, None)
        assert ms.resolve(db, company, pid, "video_final", "hard").source == "company_band"
        ms.put(db, company, pid, "video_final", None, "mock:video", {"tag": "p"}, None)
        assert ms.resolve(db, company, pid, "video_final", "hard").source == "project"
        ms.put(db, company, pid, "video_final", "hard", "mock:video", {"tag": "pb"}, None)
        r = ms.resolve(db, company, pid, "video_final", "hard")
        assert r.source == "project_band" and r.params == {"tag": "pb"}
        assert ms.resolve(db, company, pid, "video_final", "simple").source == "project"
    steps = {s["step"]: s for s in person.client.get(f"/api/projects/{p['id']}/settings/models").json()["steps"]}
    assert steps["music"]["model_id"] is None and "Choose a model for this step" in steps["music"]["message"]


def test_wrong_kind_unavailable_and_unknown_refused(person):
    r = put(person.client, "/api/settings/models", step="keyframe_draft", model_id="mock:audio")
    assert r.status_code == 422 and r.json()["detail"]["error"] == "wrong_kind"
    assert "audio model" in r.json()["detail"]["message"] and "image model" in r.json()["detail"]["message"]
    r = put(person.client, "/api/settings/models", step="keyframe_draft", model_id="comfyui:qwen-image")
    assert r.status_code == 422 and r.json()["detail"]["error"] == "unavailable"
    assert "not configured" in r.json()["detail"]["message"]
    r = put(person.client, "/api/settings/models", step="keyframe_draft", model_id="nope:model")
    assert r.status_code == 422 and r.json()["detail"]["error"] == "not_in_catalogue"
    r = put(person.client, "/api/settings/models", step="image_edit", model_id="mock:video")
    assert r.status_code == 422


def test_only_model_managers_change_company_settings(person):
    artist = new_member(person, "artist")
    assert put(artist.client, "/api/settings/models", step="music", model_id="mock:audio").status_code == 403
    assert artist.client.get("/api/settings/models").status_code == 200


def test_band_suggestion_on_shot_list(person):
    p = person.project()
    with owner_engine().begin() as c:
        for code, band in (("1", "hard"), ("2", "simple"), ("3", None)):
            c.execute(text("insert into shots (company_id, project_id, code, complexity_band, position) "
                           "values (:c, :p, :code, :b, :pos)"),
                      {"c": person.company_id, "p": p["id"], "code": code, "b": band, "pos": int(code)})
    base = f"/api/projects/{p['id']}"
    assert put(person.client, "/api/settings/models", step="video_final", model_id="mock:video").status_code == 200
    assert put(person.client, f"{base}/settings/models", step="video_final", band="hard",
               model_id="mock:video", params={"model": "C"}).status_code == 200
    got = {s["code"]: s for s in person.client.get(f"{base}/shots/model-suggestions").json()}
    assert got["1"]["source"] == "project_band" and got["1"]["model_id"] == "mock:video"
    assert got["2"]["source"] == "company" and got["3"]["source"] == "company"


# --- 5.2 licences ----------------------------------------------------------------------------------

def test_defaults_file_matches_known_models():
    q = licences.studio_facts("comfyui:qwen-image-edit")
    assert q.research_only and q.source_url and q.source == "studio"
    m = licences.studio_facts("kie:minimax-h3")
    assert set(m.barred_territories) == {"US", "EU", "UK", "KR"}
    assert licences.studio_facts("other:model").source == "none"


def test_private_default_shows_no_warning(person):
    p = person.project()
    assert person.client.get(f"/api/projects/{p['id']}/usage").json() == {"intended_use": "private", "territories": []}
    with tenant_session(person.company_id) as db:
        assert licences.warnings_for(db, person.company_id, p["id"], "comfyui:qwen-image") == []


def test_research_only_on_client_work_warns_and_barred_territory_named(person):
    p = person.project()
    r = put(person.client, f"/api/projects/{p['id']}/usage", intended_use="client", territories=["us", "IN"])
    assert r.status_code == 200 and r.json()["territories"] == ["IN", "US"]
    with tenant_session(person.company_id) as db:
        w = licences.warnings_for(db, person.company_id, p["id"], "comfyui:qwen-image")
        assert [x.code for x in w] == ["research_only"] and "client" in w[0].message
        w = licences.warnings_for(db, person.company_id, p["id"], "kie:minimax-h3")
        assert [x.code for x in w] == ["barred_territory"] and "the United States" in w[0].message
        assert w[0].territories == ["US"]


def test_owner_edits_licence_facts(person):
    r = person.client.patch("/api/models/mock:image/licence",
                            json={"research_only": True, "source_url": "https://example.com/licence"})
    assert r.status_code == 200, r.text
    lic = r.json()["licence"]
    assert lic["research_only"] and lic["source_url"] == "https://example.com/licence"
    assert lic["checked_at"] and lic["source"] == "company"
    artist = new_member(person, "artist")
    assert artist.client.patch("/api/models/mock:image/licence", json={"research_only": False}).status_code == 403
    assert person.client.patch("/api/models/mock:image/licence",
                               json={"source_url": "javascript:alert(1)"}).status_code == 422
    p = person.project()
    put(person.client, f"/api/projects/{p['id']}/usage", intended_use="commercial")
    r = put(person.client, f"/api/projects/{p['id']}/settings/models", step="keyframe_draft", model_id="mock:image")
    steps = {s["step"]: s for s in r.json()["steps"]}
    assert [w["code"] for w in steps["keyframe_draft"]["warnings"]] == ["research_only"]


def test_credits_list_both_lines(person):
    p = person.project()
    for mid, line in (("mock:image", "Pictures by Mock Image."), ("mock:video", "Video by Mock Video.")):
        assert person.client.patch(f"/api/models/{mid}/licence", json={"credit_line": line}).status_code == 200
    with owner_engine().begin() as c:
        for mid in ("mock:image", "mock:video", "mock:video", "mock:audio"):
            c.execute(text("insert into generation_runs (company_id, project_id, provider_id, model_id, operation, "
                           "state) values (:c, :p, 'mock', :m, 'x', 'succeeded')"),
                      {"c": person.company_id, "p": p["id"], "m": mid})
    credits = person.client.get(f"/api/projects/{p['id']}/credits").json()
    assert sorted(c["credit_line"] for c in credits) == ["Pictures by Mock Image.", "Video by Mock Video."]



def test_model_suggestions_show_a_client_only_shared_shots(person):
    """Security review: a client must not learn of shots that were not shared with them."""
    import uuid as _uuid

    from peoplehelpers import new_member, uid
    from studio.db import tenant_session
    from studio.preproduction.models import Shot
    client = new_member(person, "client", "Cleo")
    pid = person.project("Suggestions")["id"]
    assert person.client.post(f"/api/projects/{pid}/members", json={"user_id": uid(client), "role": "client"}
                              ).status_code == 201
    with tenant_session(person.company_id) as db:
        for i, code in enumerate(("1A", "1B")):
            db.add(Shot(company_id=_uuid.UUID(person.company_id), project_id=_uuid.UUID(pid), code=code, position=i))
    url = f"/api/projects/{pid}/shots/model-suggestions"
    assert [s["code"] for s in person.client.get(url).json()] == ["1A", "1B"]
    assert client.client.get(url).json() == []
