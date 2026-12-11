# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pre-production cards (3.1-3.4): setup from the approved breakdown, suggested order and next, the
drafting job (kept pictures as image inputs, prompts stored separately), structured scene and music
cards, and needs-a-look when a newer breakdown is approved."""
import base64
import uuid

import pytest

from jobhelpers import clear_queue
from prepro import (DATA, api, approve, approve_latest_breakdown, card, data, draft, run_breakdown, scene_data,
                    plan, setup_cards, upload_png, version, with_breakdown)
from studio.db import tenant_session
from studio.llm import anthropic_api, claude_cli
from studio.llm.base import ImageInput, Request
from studio.llm.fake import FAKE
from studio.preproduction.briefs import cards as brief
from studio.preproduction.models import BreakdownElement
from studio.references.models import Reference, ReferenceLink
from studio.llm.untrusted import _label

ORDER = ["character:mom", "character:june", "location:kitchen", "location:pit-head", "prop:safety-lamp",
         "prop:winding-wheel", "scene:1", "scene:2", "music:score"]


@pytest.fixture
def fake():
    clear_queue()
    FAKE.reset()
    yield FAKE
    FAKE.reset()
    clear_queue()


# ---------------------------------------------------------------- 3.1 setup and order

def test_setup_needs_an_approved_breakdown(person, fake):
    project = person.project()
    r = person.client.post(api(project, "/cards/setup"))
    assert r.status_code == 409 and r.json()["error"] == "breakdown_not_approved"


def test_suggested_order_and_next(person, fake):
    project = with_breakdown(person)
    out = setup_cards(person, project)
    assert [c["key"] for c in out["cards"]] == ORDER
    assert out["next"] == "character:mom" and out["cards"][0]["next"] is True
    assert all(c["asset_id"] for c in out["cards"][:6]) and all(c["status"] == "empty" for c in out["cards"])
    r = person.client.post(api(project, "/cards/character:mom/versions"), json={"body": "# MOM\n## Look\nTall."})
    assert r.status_code == 201, r.text
    approve(person, project, r.json()["id"])
    out = person.client.get(api(project, "/cards")).json()
    assert out["next"] == "character:june"
    assert [c["next"] for c in out["cards"]].count(True) == 1


def test_setup_twice_adds_exactly_one_card(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    r = person.client.post(api(project, "/cards/prop:safety-lamp/versions"), json={"body": "# Lamp\nBrass."})
    kept = r.json()["id"]
    with tenant_session(person.company_id) as db:
        assets_before = db.query(BreakdownElement).filter(BreakdownElement.asset_id.is_not(None)).count()
    bigger = data(props=DATA["props"] + [{"name": "Lunch tin", "why": "what she packs", "first_line": 9}])
    run_breakdown(person, project, bigger)
    approve_latest_breakdown(person, project)
    out = setup_cards(person, project)
    keys = [c["key"] for c in out["cards"]]
    assert len(keys) == len(ORDER) + 1 and "prop:lunch-tin" in keys
    assert keys.index("prop:lunch-tin") < keys.index("scene:1")  # props before scenes
    again = person.client.post(api(project, "/cards/setup")).json()
    assert [c["key"] for c in again["cards"]] == keys  # idempotent
    lamp = card(person, project, "prop:safety-lamp")
    assert [v["id"] for v in lamp["versions"]] == [kept]
    with tenant_session(person.company_id) as db:
        assert db.query(BreakdownElement).filter(BreakdownElement.asset_id.is_not(None)).count() == assets_before + 1


def test_reviewer_cannot_set_up_or_draft(person, fake):
    from peoplehelpers import new_member
    project = with_breakdown(person)
    rae = new_member(person, "reviewer", "Rae")
    assert rae.client.get(api(project, "/cards")).status_code == 200
    r = rae.client.post(api(project, "/cards/setup"))
    assert r.status_code == 403 and r.json()["permission"] == "content.edit"


# ---------------------------------------------------------------- 3.2 drafting with pictures

CHARACTER_CARD = """# MOM

## Who they are
A miner's wife.
## Look
Forties, coal dust in the creases of her hands, hair pinned under a scarf.
## Reference sheet prompt
```prompt
three-panel character sheet, woman in her forties, grey wool scarf, flat 18% grey background
```
## Continuity locks
- scarf always grey
"""


def keep_pictures(person, project, asset_id, n):
    media = [upload_png(person, project, f"ref{i}.png") for i in range(n)]
    with tenant_session(person.company_id) as db:
        for i, m in enumerate(media):
            ref = Reference(company_id=uuid.UUID(person.company_id), project_id=uuid.UUID(project["id"]),
                            media_id=uuid.UUID(m), status="kept", origin="upload", title=f"ref {i}",
                            note=f"note {i}")
            db.add(ref)
            db.flush()
            db.add(ReferenceLink(reference_id=ref.id, target_kind="asset", target_id=uuid.UUID(asset_id),
                                 company_id=uuid.UUID(person.company_id)))
    return media


def test_character_card_with_kept_pictures(person, fake):
    project = with_breakdown(person)
    mom = next(c for c in setup_cards(person, project)["cards"] if c["key"] == "character:mom")
    media = keep_pictures(person, project, mom["asset_id"], 2)
    res = draft(person, project, "character:mom", text=CHARACTER_CARD)
    call = FAKE.calls[-1]
    assert [img.media_id for img in call.images] == media
    assert all(img.media_type == "image/png" and img.data.startswith(b"\x89PNG") for img in call.images)
    assert "Picture 1 — note 0" in call.prompt and "Picture 2 — note 1" in call.prompt
    assert "approved_script" in call.prompt and "approved_breakdown" in call.prompt
    v = version(person, res["version_id"])
    assert [p["media_id"] for p in v.data["pictures_used"]] == media
    assert v.data["prompts"] == [{"label": "Reference sheet prompt",
                                  "text": "three-panel character sheet, woman in her forties, grey wool scarf, "
                                          "flat 18% grey background"}]
    assert v.lineage["briefs"] == ["system@1", "card@1"] and v.by_model and v.role == "draft"
    assert res["pictures_used"] == 2


def test_estimate_uses_the_draft_prompt(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    r = person.client.get(api(project, "/cards/scene:1/estimate"))
    assert r.status_code == 200, r.text
    est = r.json()
    assert est["input_chars"] > 1000 and est["model"] and "cost_usd" in est
    assert person.client.get(api(project, "/cards/scene:9/estimate")).status_code == 404


def test_related_approved_cards_go_into_the_prompt(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    approve(person, project, draft(person, project, "character:mom", text=CHARACTER_CARD)["version_id"])
    draft(person, project, "location:kitchen", text="# Kitchen\n## Reference prompt\n```prompt\nempty kitchen\n```")
    call = FAKE.calls[-1]
    assert f'source="{_label("approved_card: MOM")}"' in call.prompt and not call.images
    assert "approved_script" not in call.prompt  # a location card does not get the script


def test_revision_answers_open_notes(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    v1 = draft(person, project, "prop:safety-lamp", text="# Lamp\nBrass.")["version_id"]
    r = person.client.post(api(project, f"/versions/{v1}/notes"), json={"text": "Make it older."})
    assert r.status_code == 201, r.text
    FAKE.reply("preproduction.card", text="# Lamp\nOld brass.")
    r = person.client.post(api(project, "/cards/prop:safety-lamp/drafts"), json={"from_version_id": v1})
    from prepro import wait_job
    row = wait_job(person, r.json()["id"])
    assert "Make it older." in FAKE.calls[-1].prompt and 'source="previous_version"' in FAKE.calls[-1].prompt
    v2 = version(person, row.result["version_id"])
    assert v2.role == "revision" and v2.n == 2
    notes = person.client.get(api(project, f"/versions/{v1}/notes")).json()
    assert notes[0]["done_by_version_id"] == str(v2.id)


def test_adapters_send_pictures():
    img = ImageInput(media_id="m1", media_type="image/png", data=b"\x89PNGabc")
    req = Request("f", "sys", "the prompt", "claude-opus-5-5", images=(img,))
    content = anthropic_api.build_params(req)["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "Picture 1"}
    assert content[1]["source"] == {"type": "base64", "media_type": "image/png",
                                    "data": base64.b64encode(b"\x89PNGabc").decode()}
    assert content[-1] == {"type": "text", "text": "the prompt"}
    assert anthropic_api.build_params(Request("f", "s", "p", "m"))["messages"][0]["content"] == "p"


def test_claude_cli_writes_pictures_and_grants_read(tmp_path):
    img = ImageInput(media_id="m1", media_type="image/jpeg", data=b"\xff\xd8\xffjpeg")
    block = claude_cli.picture_paths((img,), tmp_path)
    assert (tmp_path / "picture-1.jpg").read_bytes() == b"\xff\xd8\xffjpeg"
    assert f"Picture 1: {tmp_path / 'picture-1.jpg'}" in block
    args = claude_cli.build_command(Request("f", "s", "p", "m"), "claude", tools=("Read",), add_dirs=(str(tmp_path),))
    assert args[args.index("--allowedTools") + 1] == "Read" and str(tmp_path) in args


def test_text_prompts_take_their_heading():
    body = "# X\n## Look\nplain\n## Reference prompt\n```prompt\nan old lamp\n```\n## Other\n```prompt\n\n```\n"
    assert brief.text_prompts(body) == [{"label": "Reference prompt", "text": "an old lamp"}]
    assert set(brief.CARD_SHAPE) == {"character", "location", "prop", "scene", "music"}
    assert "```prompt" in brief.PROMPT_RULE


# ---------------------------------------------------------------- 3.3 structured scene and music cards

def test_three_beat_scene_yields_three_shot_plans(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    res = draft(person, project, "scene:1", data=scene_data([plan("1A"), plan("1B", move="dolly in"), plan("1C")]))
    call = FAKE.calls[-1]
    assert call.schema["properties"]["beats"]["minItems"] == 3 and "1A, 1B, 1C" in call.prompt
    v = version(person, res["version_id"])
    assert [p["beat_id"] for p in v.data["card"]["beats"]] == ["1A", "1B", "1C"]
    assert "### Beat 1B" in v.body and "dolly in" in v.body and "## The scene's job" in v.body
    assert {p["label"] for p in v.data["prompts"]} >= {"Beat 1A keyframe", "Beat 1C motion"}
    assert "audit" not in v.data


def test_scene_plans_are_aligned_to_the_beats(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    # the fake's default answer has the right count but no real ids: assigned by position
    res = draft(person, project, "scene:2", data=None)
    v = version(person, res["version_id"])
    assert [p["beat_id"] for p in v.data["card"]["beats"]] == ["2A", "2B"]
    plans, audit = brief_align([plan("1A")], ["1A", "1B"])
    assert [p["beat_id"] for p in plans] == ["1A", "1B"] and "1B" in audit[0]


def brief_align(plans, ids):
    from studio.preproduction.cards import align_plans
    return align_plans(plans, ids, {i: {"shown": f"shown {i}", "seconds": 5} for i in ids})


def test_music_card_cue_sheet(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    cue = {"cue": "1M1", "scenes": "1A-1C", "feel": "dread held back", "tempo": "60 bpm", "instrumentation": "cello",
           "prominence": "under", "diegetic": False, "soundalike": "a slow hymn", "licensing": "original"}
    music = {"job": "Hold the dread.", "cues": [cue], "silences": "2B is silent.", "motif": "three notes",
             "prompts": [{"cue": "1M1", "prompt": "solo cello, low, 60 bpm"}]}
    v = version(person, draft(person, project, "music:score", data=music)["version_id"])
    assert v.data["card"]["cues"] == [cue]
    assert "| 1M1 | 1A-1C | dread held back | 60 bpm | cello | under | no | a slow hymn | original |" in v.body
    assert v.data["prompts"] == [{"label": "Cue 1M1", "text": "solo cello, low, 60 bpm", "cue": "1M1"}]


# ---------------------------------------------------------------- 3.4 needs a look

def test_cards_need_a_look_when_a_newer_breakdown_is_approved(person, fake):
    project = with_breakdown(person)
    setup_cards(person, project)
    vid = draft(person, project, "location:kitchen", text="# Kitchen")["version_id"]
    approve(person, project, vid)
    assert card(person, project, "location:kitchen")["card"]["status"] == "approved"
    run_breakdown(person, project, data(logline="A changed logline."))
    approve_latest_breakdown(person, project)
    kitchen = card(person, project, "location:kitchen")["card"]
    assert kitchen["status"] == "needs_a_look"
    assert kitchen["approved_version_id"] == vid and "breakdown v1" in kitchen["needs_a_look_reason"]
    fresh = draft(person, project, "location:kitchen", text="# Kitchen again")["version_id"]
    assert card(person, project, "location:kitchen")["card"]["status"] == "review"
    assert version(person, fresh).based_on != version(person, vid).based_on
