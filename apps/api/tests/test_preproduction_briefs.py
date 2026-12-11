# SPDX-License-Identifier: AGPL-3.0-or-later
"""2.1: the breakdown schema, brief and Markdown ported from prototype/server/briefs.py."""
import copy
import importlib.util
import json
import pathlib

import jsonschema
import pytest

from studio.preproduction import briefs
from studio.writing.prompts import Fact, Film

REPO = pathlib.Path(__file__).resolve().parents[3]
FIX = pathlib.Path(__file__).resolve().parent / "fixtures" / "preproduction"


@pytest.fixture(scope="module")
def proto():
    spec = importlib.util.spec_from_file_location("proto_briefs_pp", REPO / "prototype/server/briefs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def data():
    return json.loads((FIX / "breakdown.json").read_text())


def test_schema_accepts_the_fixture(data):
    jsonschema.Draft202012Validator.check_schema(briefs.BREAKDOWN_SCHEMA)
    jsonschema.validate(data, briefs.BREAKDOWN_SCHEMA)


def test_schema_requires_script_links(data):
    bad = copy.deepcopy(data)
    del bad["acts"][0]["scenes"][0]["beats"][0]["script_lines"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, briefs.BREAKDOWN_SCHEMA)
    bad = copy.deepcopy(data)
    del bad["props"][0]["first_line"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, briefs.BREAKDOWN_SCHEMA)


def test_schema_is_the_prototype_schema_plus_line_links(proto):
    ours = briefs.schema()
    acts = ours["properties"]["acts"]["items"]["properties"]["scenes"]["items"]
    for node in (acts, acts["properties"]["beats"]["items"]):
        node["required"].remove("script_lines")
        del node["properties"]["script_lines"]
    for key in ("cast", "locations", "props"):
        item = ours["properties"][key]["items"]
        item["required"].remove("first_line")
        del item["properties"]["first_line"]
    assert ours == proto.BREAKDOWN_SCHEMA


def test_markdown_from_fixture_matches_prototype(proto, data):
    md = briefs.breakdown_md(data, "The Lamp")
    assert md == proto.breakdown_md(data, "The Lamp")
    assert md.startswith("# Breakdown — The Lamp\n\n_A miner's wife")
    assert "- Runtime: 0.6 min" in md
    assert "### 1. INT. KITCHEN - NIGHT — Wick turned down" in md
    assert "| 1B | June in the doorway; Mom does not look up. |" in md
    assert "- **Safety lamp** — Dad's lamp; the thing she cannot put down." in md


def test_task_prompt_ports_the_prototype_instruction(proto):
    script = (FIX / "script.fountain").read_text()
    film = Film(title="The Lamp", facts=[Fact("The pit is in the Rhondda", "decided")])
    p = briefs.breakdown(film, script, lessons="- Nobody looks into the lens.")
    old = proto.breakdown({"title": "The Lamp"}, script)
    instruction = old.split("</approved_script>\n\n", 1)[1]
    assert instruction in p.text
    assert " 5| A narrow kitchen." in p.text and "26| The wheel starts to turn." in p.text
    assert "`script_lines` as [first, last]" in p.text and "`first_line`" in p.text
    assert "HOUSE LESSONS" in p.system and "- Nobody looks into the lens." in p.system
    assert "The pit is in the Rhondda" not in p.system and "The pit is in the Rhondda" in p.text  # untrusted (agent-security 2.3)
    assert p.briefs == ["system@1", "breakdown@1", "facts@1"]  # facts are now used in the task


def test_rerun_prompt_carries_previous_breakdown_and_notes(data):
    film = Film(title="The Lamp")
    p = briefs.breakdown(film, "INT. ROOM - DAY", prev_data=data, notes=["Merge 1C into 1A"], lessons="")
    assert "<previous_breakdown>" in p.text and "Merge 1C into 1A" in p.text
    assert "Improve the previous breakdown" not in p.text
    p2 = briefs.breakdown(film, "INT. ROOM - DAY", prev_data=data, lessons="")
    assert "Improve the previous breakdown where it is weakest." in p2.text
    assert "HOUSE LESSONS" not in p2.system


def test_numbered_lines():
    assert briefs.numbered("a\n\nb") == "1| a\n2| \n3| b"
    assert briefs.line_count("a\n\nb") == 3
