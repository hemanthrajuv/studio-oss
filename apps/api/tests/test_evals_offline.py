# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 2.1-2.3: replay recordings, the offline harness against baselines, and the quoted record mode.
Runs on a fixture library in a temp folder; the fake adapter stands in for the real model when recording."""
import json
import uuid

import pytest

from libraryhelpers import CRITERIA, make_library, prompt_version, rubric_version
from studio.evals import offline, replay
from studio.evals.__main__ import main as cli
from studio.library import loader, schema, tool
from studio.library.schema import jtext
from studio.llm.base import Request
from studio.llm.fake import FAKE


def rows():
    r = schema.empty()
    r["prompts"] = [{"key": "keyframe.still", "title": "Still", "scenario_key": None,
                     "model_families": jtext(["flux"]), "source_entry_id": None}]
    r["prompt_versions"] = [prompt_version("keyframe.still", 1, "Still of {{subject}}, not at the camera.")]
    r["rubrics"] = [{"key": "keyframe-basics", "title": "Keyframe basics", "applies_to": jtext(["keyframe"]),
                     "source_entry_id": None}]
    r["rubric_versions"] = [rubric_version("keyframe-basics", 1, CRITERIA)]
    r["eval_sets"] = [{"key": "stills", "title": "Stills", "prompt_key": "keyframe.still",
                       "rubric_key": "keyframe-basics", "description": None},
                      {"key": "redteam", "title": "Red team", "prompt_key": None, "rubric_key": None,
                       "description": None}]
    r["eval_cases"] = [{"id": str(uuid.uuid4()), "set_key": "stills", "number": n + 1,
                        "inputs": jtext({"variables": {"subject": s}, "seed": 10 + n, "critical": n == 0}),
                        "expected_verdict": "approved", "media": jtext([]), "note": None,
                        "created_at": "2026-12-11T00:00:00Z"} for n, s in enumerate(["Nell", "Ash", "Ray"])]
    return r


JUDGE = {"criteria": [{"key": "gaze", "score": 0.9, "note": "eyes off the lens", "failed_tiles": []},
                      {"key": "identity", "score": 0.8, "note": "matches", "failed_tiles": []}],
         "notes": "holds"}


@pytest.fixture
def lib_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_JUDGE_MODEL", "judge-model-x")
    make_library(tmp_path, rows())
    FAKE.reset()
    FAKE.reply(offline.JUDGE_FEATURE, data=JUDGE)
    yield tmp_path
    FAKE.reset()


def recorded(lib_dir):
    return offline.record(sets=["stills"], provider_id="mock", yes=True, directory=lib_dir, adapter=FAKE,
                          out=lambda s: None)


def test_the_judge_is_told_what_each_picture_case_asked_for(tmp_path, monkeypatch):
    """A picture case is judged against its own spec: the judge sees the request the picture was made from and the
    case's variables, so it can check a count or a colour (not only "case N")."""
    monkeypatch.setenv("STUDIO_JUDGE_MODEL", "judge-model-x")
    r = rows()
    r["prompt_versions"] = [prompt_version("keyframe.still", 1, "Still of {{subject}}. {{count}}. {{colour}}.")]
    r["eval_cases"] = [{"id": str(uuid.uuid4()), "set_key": "stills", "number": 1,
                        "inputs": jtext({"variables": {"subject": "a market stall",
                                                       "count": "Exactly three lanterns, no more and no fewer",
                                                       "colour": "Every lantern is red"}, "seed": 7}),
                        "expected_verdict": "approved", "media": jtext([]), "note": None,
                        "created_at": "2026-12-11T00:00:00Z"}]
    make_library(tmp_path, r)
    FAKE.reset()
    FAKE.reply(offline.JUDGE_FEATURE, data=JUDGE)
    try:
        offline.record(sets=["stills"], provider_id="mock", yes=True, directory=tmp_path, adapter=FAKE,
                       out=lambda s: None)
        judged = [c.prompt for c in FAKE.calls if c.feature == offline.JUDGE_FEATURE]
    finally:
        FAKE.reset()
    assert len(judged) == 1
    assert "Exactly three lanterns, no more and no fewer" in judged[0] and "Every lantern is red" in judged[0]
    assert "Still of a market stall." in judged[0]


# --- 2.1 replay ------------------------------------------------------------------------------------------

def test_a_recorded_case_replays_byte_identical(lib_dir):
    root = lib_dir / "recordings"
    rec = replay.Recorder(root, FAKE)
    rec.ctx = replay.Context(set_key="stills", case="1", version="v1", prompt_version_id="pv-1")
    req = Request(feature="writing.draft", system="You write.", prompt="Write a line about Nell.", model="m")
    FAKE.reply("writing.draft", text="Nell turns from the lens — “quietly”.")
    first = rec(req)
    FAKE.reset()  # the model would now answer differently; the replay must not ask it
    with replay.replaying(root) as r:
        r.ctx = replay.Context(set_key="stills", case="1", version="v1", prompt_version_id="pv-1")
        again = FAKE.complete(req, None)
    assert again.text.encode() == first.text.encode() and again.model == "m"
    assert FAKE.calls == []


def test_a_changed_rendered_prompt_is_a_missing_recording(lib_dir):
    root = lib_dir / "recordings"
    rec = replay.Recorder(root, FAKE)
    rec.ctx = replay.Context(set_key="stills", case="2", version="v1", prompt_version_id="pv-1")
    rec(Request(feature="f", system="s", prompt="Still of Ash.", model="m"))
    with replay.replaying(root) as r:
        r.ctx = replay.Context(set_key="stills", case="2", version="v1", prompt_version_id="pv-1")
        with pytest.raises(replay.MissingRecording) as e:
            FAKE.complete(Request(feature="f", system="s", prompt="Still of Ash, lit.", model="m"), None)
    msg = str(e.value)
    assert "case 2" in msg and "stills" in msg and "python -m studio.evals offline --set stills --record" in msg


# --- 2.3 record ------------------------------------------------------------------------------------------

def test_record_without_a_yes_writes_and_spends_nothing(lib_dir):
    said = []
    out = offline.record(sets=["stills"], provider_id="mock", ask=lambda q: "n", directory=lib_dir, adapter=FAKE,
                         out=said.append)
    assert out is None
    assert any("Quote for recording" in s for s in said) and any("total $" in s for s in said)
    assert not (lib_dir / "recordings").exists()
    assert tool.load_rows(lib_dir)["eval_baselines"] == []
    assert FAKE.calls == []  # no model was asked


def test_record_with_a_yes_writes_recordings_and_one_baseline_then_offline_passes(lib_dir):
    results = recorded(lib_dir)
    assert results and results[0].mean == pytest.approx(0.86)
    files = sorted((lib_dir / "recordings" / "stills").rglob("*.json"))
    assert len(files) == 3 and json.loads(files[0].read_text())["kind"] == "judge"
    lib = loader.load(tool.sqlite_path(lib_dir))
    assert len(lib.eval_baselines) == 1 and lib.eval_baselines[0].cases == 3
    assert lib.eval_baselines[0].judge_key in lib.judges
    FAKE.reset()  # offline never asks the model
    got = offline.run(directory=lib_dir)
    by = {r.set_key: r for r in got}
    assert by["stills"].status == "pass" and by["stills"].mean == pytest.approx(0.86)
    assert by["redteam"].status == "no_prompt"
    assert FAKE.calls == []


def test_re_recording_uses_the_judge_asked_for_not_the_old_baselines(lib_dir, monkeypatch):
    """A placeholder baseline judged by `fake` must not pin later recordings to `fake`: record mode judges with
    the configured judge (STUDIO_JUDGE_MODEL) and the new baseline names it."""
    recorded(lib_dir)                                     # baseline judged by judge-model-x
    monkeypatch.setenv("STUDIO_JUDGE_MODEL", "judge-model-y")
    FAKE.reset()
    FAKE.reply(offline.JUDGE_FEATURE, data=JUDGE)
    recorded(lib_dir)
    assert {c.model for c in FAKE.calls if c.feature == offline.JUDGE_FEATURE} == {"judge-model-y"}
    lib = loader.load(tool.sqlite_path(lib_dir))
    assert "judge-model-y" in {lib.judges[b.judge_key].judge_model for b in lib.eval_baselines}


def test_record_quote_includes_the_provider_price(lib_dir):
    lib = loader.load(tool.sqlite_path(lib_dir))
    p = offline.plan(lib, lib.eval_sets["stills"])
    for i, (c, req, prompt) in enumerate(p.cases):
        p.cases[i] = (c, req.model_copy(update={"params": {"mock_price_usd": 0.25}}), prompt)
    provider, account = offline.provider_account("mock")
    q = offline.quote([p], provider, account)
    assert q.generation_usd == pytest.approx(0.75) and q.outputs == 3


# --- 2.2 offline -----------------------------------------------------------------------------------------

def test_unchanged_code_passes_and_the_report_lists_every_set(lib_dir, tmp_path):
    recorded(lib_dir)
    FAKE.reset()
    report = tmp_path / "eval-report.json"
    assert cli(["offline", "--dir", str(lib_dir), "--report", str(report)]) == 0
    body = json.loads(report.read_text())
    assert body["ok"] is True and {s["set_key"] for s in body["sets"]} == {"stills", "redteam"}


def test_a_parser_dropping_a_field_fails_naming_set_version_means_and_cases(lib_dir, monkeypatch):
    recorded(lib_dir)
    from studio.review import checks
    real = checks.score

    def dropping(r, answer, grid):  # the critique parser loses the gaze score: it reads as 0
        crit = [{**c, "score": 0.0} if c["key"] == "gaze" else c for c in answer["criteria"]]
        return real(r, {**answer, "criteria": crit}, grid)
    monkeypatch.setattr(checks, "score", dropping)
    got = {r.set_key: r for r in offline.run(directory=lib_dir)}["stills"]
    assert got.status == "fail"
    assert "stills" in got.message and "keyframe.still v1" in got.message
    assert "0.8600" in got.message and f"{got.mean:.4f}" in got.message
    assert {c["case"] for c in got.changed_cases} == {"1", "2", "3"}
    assert "critical case 1 now fails" in got.message
    assert cli(["offline", "--dir", str(lib_dir), "--report", str(lib_dir / "r.json")]) == 1


def test_a_new_version_without_recordings_fails_naming_it_and_the_command(lib_dir):
    recorded(lib_dir)
    r = tool.load_rows(lib_dir)
    for v in r["prompt_versions"]:
        v["status"] = "retired"
    r["prompt_versions"].append(prompt_version("keyframe.still", 2, "Still of {{subject}}, eyes off the lens."))
    tool.save(r, lib_dir)
    loader.clear_cache()
    got = {x.set_key: x for x in offline.run(directory=lib_dir)}["stills"]
    assert got.status == "missing_recording" and got.version == "v2"
    assert "prompt version v2" in got.message and "--set stills --record" in got.message


def test_offline_evals_on_the_repository_library(tmp_path):
    """What `make test` runs: every shipped set replayed (no credentials, no model call), all green."""
    FAKE.reset()
    results = offline.run()
    body = offline.report(results, tmp_path / "eval-report.json")
    lib = loader.load(tool.sqlite_path())
    assert {s["set_key"] for s in body["sets"]} == set(lib.eval_sets)
    assert body["ok"], offline.summary(results)
    assert FAKE.calls == []
