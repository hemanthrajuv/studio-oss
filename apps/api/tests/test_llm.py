# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model gateway (specs/model-gateway): fake source in tests, recording, adapters."""
import json
import pathlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from studio.config import Settings
from studio.db import tenant_session
from studio.llm import LLMError, Request, gateway
from studio.llm import anthropic_api, claude_cli
from studio.llm.fake import FAKE, minimal_instance

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
SCHEMA = {"type": "object", "required": ["shots"], "additionalProperties": False,
          "properties": {"shots": {"type": "array", "items": {
              "type": "object", "required": ["n", "size"],
              "properties": {"n": {"type": "integer"}, "size": {"type": "string"}}}}}}


@pytest.fixture(autouse=True)
def _fake():
    FAKE.reset()
    yield
    FAKE.reset()


def calls(person, feature):
    with tenant_session(person.company_id) as db:
        return db.execute(text("select model, source, ok, error, input_chars, output_chars, duration_ms, "
                               "cost_usd, project_id, job_id from model_calls where feature = :f "
                               "order by created_at"), {"f": feature}).mappings().all()


def call(person, feature, **kw):
    return gateway.complete(feature=feature, system="You write films.", prompt="A lighthouse at dawn.",
                            model="claude-opus-5-5", company_id=person.company_id,
                            **{"agent": "demo", **kw})  # test features have no policy of their own


# --- gateway + fake --------------------------------------------------------------------------

def test_text_call_is_recorded(person):
    project = person.project()
    r = call(person, "t.text", project_id=project["id"])
    assert r.text == "[fake t.text] A lighthouse at dawn."
    [row] = calls(person, "t.text")
    assert (row["model"], row["source"], row["ok"], row["error"]) == ("claude-opus-5-5", "fake", True, None)
    assert row["input_chars"] == len("You write films.") + len("A lighthouse at dawn.")
    assert row["output_chars"] == len(r.text) and str(row["project_id"]) == project["id"]


def test_canned_reply_and_cost(person):
    FAKE.reply("t.canned", text="INT. HOUSE - NIGHT", cost_usd=0.0125)
    assert call(person, "t.canned").text == "INT. HOUSE - NIGHT"
    assert calls(person, "t.canned")[0]["cost_usd"] == Decimal("0.012500")


def test_schema_output(person):
    r = call(person, "t.schema", schema=SCHEMA)
    assert r.data == {"shots": []}
    FAKE.reply("t.schema2", data={"shots": [{"n": 1, "size": "wide"}]})
    assert call(person, "t.schema2", schema=SCHEMA).data["shots"][0]["size"] == "wide"


def test_schema_mismatch_fails_clearly_and_is_recorded(person):
    FAKE.reply("t.bad", data={"shots": [{"n": "one"}]})
    with pytest.raises(LLMError, match="does not match the schema"):
        call(person, "t.bad", schema=SCHEMA)
    [row] = calls(person, "t.bad")
    assert row["ok"] is False and "schema" in row["error"]


def test_failed_call_is_recorded_with_error_and_duration(person):
    FAKE.reply("t.fail", error="model overloaded")
    with pytest.raises(LLMError, match="model overloaded"):
        call(person, "t.fail")
    [row] = calls(person, "t.fail")
    assert (row["ok"], row["error"], row["output_chars"]) == (False, "model overloaded", 0)
    assert row["duration_ms"] >= 0


def test_streaming_delivers_text_before_completion(person):
    FAKE.reply("t.stream", text="one two three")
    chunks = []
    r = call(person, "t.stream", stream=chunks.append)
    assert "".join(chunks) == r.text == "one two three" and len(chunks) == 3


def test_invalid_schema_is_refused_before_calling(person):
    with pytest.raises(Exception):
        call(person, "t.badschema", schema={"type": "nonsense"})
    assert FAKE.calls == []


def test_minimal_instance():
    assert minimal_instance(SCHEMA) == {"shots": []}
    assert minimal_instance({"type": "string", "enum": ["a", "b"]}) == "a"


# --- source selection ------------------------------------------------------------------------

def settings(**kw):
    return Settings(_env_file=None, **kw)


def test_tests_always_use_fake():
    assert gateway.adapter_name(settings(env="test", anthropic_api_key="k", llm_adapter="anthropic")) == "fake"
    assert gateway.get_adapter().name == "fake"
    with pytest.raises(LLMError, match="never call a real model"):
        gateway.get_adapter("claude_cli")


def test_auto_selection():
    assert gateway.adapter_name(settings(env="dev")) == "claude_cli"
    assert gateway.adapter_name(settings(env="dev", anthropic_api_key="sk-test")) == "anthropic"
    assert gateway.adapter_name(settings(env="dev", llm_adapter="fake")) == "fake"


# --- the job path ----------------------------------------------------------------------------

def test_streamed_job_text_and_record(person):
    from jobhelpers import clear_queue, enqueue, events, job_row, wait_for
    from studio.jobs.worker import Worker
    clear_queue()
    FAKE.reply("demo.write", text="Light sweeps the empty sea.")
    project = person.project()
    job_id = enqueue(person, "demo.write", {"prompt": "go"}, project["id"])
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state == "succeeded")
    chunks = [p["chunk"] for k, p in events(person, job_id) if k == "text"]
    assert "".join(chunks) == "Light sweeps the empty sea." and len(chunks) > 1
    [row] = calls(person, "demo.write")
    assert row["job_id"] == job_id and row["ok"]


# --- claude_cli adapter ----------------------------------------------------------------------

def test_cli_command_construction():
    req = Request(feature="f", system="SYS", prompt="P", model="claude-opus-5-5")
    args = claude_cli.build_command(req, binary="/bin/claude")
    assert args[:2] == ["/bin/claude", "-p"]
    joined = " ".join(args)
    for flag in ("--output-format stream-json", "--verbose", "--include-partial-messages",
                 "--strict-mcp-config", "--no-session-persistence", "--model claude-opus-5-5"):
        assert flag in joined
    assert args[args.index("--setting-sources") + 1] == ""
    assert args[args.index("--tools") + 1] == ""          # no tools at all
    assert args[args.index("--system-prompt") + 1] == "SYS"
    assert "P" not in args                                 # the prompt goes on stdin
    assert "--json-schema" not in args and "--allowedTools" not in args and "--effort" not in args


def test_cli_command_with_schema_effort_and_read_tools():
    req = Request(feature="f", system="S", prompt="P", model="m", schema=SCHEMA, effort="high")
    args = claude_cli.build_command(req, binary="claude", tools=("Read",), add_dirs=("/refs",))
    assert json.loads(args[args.index("--json-schema") + 1]) == SCHEMA
    assert args[args.index("--effort") + 1] == "high"
    assert args[args.index("--allowedTools") + 1] == "Read"
    assert args[args.index("--add-dir") + 1] == "/refs"


def lines(name):
    return (FIXTURES / name).read_text().splitlines(keepends=True)


def test_cli_parses_streamed_text():
    chunks = []
    parsed = claude_cli.parse_stream(lines("claude_stream_text.jsonl"), chunks.append)
    assert chunks == ["INT. LIGHTHOUSE", " - DAWN\n\nThe lamp", " turns once, then stops."]
    assert parsed.cost_usd == Decimal("0.004585") and parsed.model == "claude-opus-5-5"
    r = claude_cli.result_from(parsed, Request("f", "s", "p", "claude-opus-5-5"), 0)
    assert r.text == "INT. LIGHTHOUSE - DAWN\n\nThe lamp turns once, then stops."


def test_cli_parses_structured_output():
    chunks = []
    parsed = claude_cli.parse_stream(lines("claude_stream_schema.jsonl"), chunks.append)
    assert "".join(chunks) == '{"shots": [{"n": 1, "size": "wide"}]}'
    r = claude_cli.result_from(parsed, Request("f", "s", "p", "m", schema=SCHEMA), 0)
    assert r.data == {"shots": [{"n": 1, "size": "wide"}]}


def test_cli_error_result_and_exit_code():
    parsed = claude_cli.parse_stream(lines("claude_stream_error.jsonl"))
    with pytest.raises(LLMError, match="529 Overloaded"):
        claude_cli.result_from(parsed, Request("f", "s", "p", "m"), 1)
    ok = claude_cli.parse_stream(lines("claude_stream_text.jsonl"))
    with pytest.raises(LLMError, match="claude exited 2: boom"):
        claude_cli.result_from(ok, Request("f", "s", "p", "m"), 2, "boom\n")
    with pytest.raises(LLMError, match="structured"):
        claude_cli.result_from(ok, Request("f", "s", "p", "m", schema=SCHEMA), 0)


def test_cli_adapter_runs_a_process(tmp_path):
    """The adapter end to end against a stand-in executable that replays the recorded stream."""
    script = tmp_path / "claude"
    script.write_text(f"#!/bin/sh\ncat > /dev/null\ncat {FIXTURES / 'claude_stream_text.jsonl'}\n")
    script.chmod(0o755)
    chunks = []
    r = claude_cli.ClaudeCLIAdapter(binary=str(script)).complete(Request("f", "s", "prompt", "m"), chunks.append)
    assert r.text.startswith("INT. LIGHTHOUSE") and len(chunks) == 3 and r.cost_usd == Decimal("0.004585")


def test_cli_fence_is_cleaned():
    assert claude_cli.clean("```\nhello\n```") == "hello"


# --- anthropic adapter -----------------------------------------------------------------------

class FakeStream:
    def __init__(self, chunks, message):
        self.text_stream, self.message = chunks, message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, chunks, message):
        self.seen = None
        outer = self

        class Messages:
            def stream(self, **params):
                outer.seen = params
                return FakeStream(chunks, message)

        self.messages = Messages()


def message(text, stop="end_turn", model="claude-opus-5-5"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop, model=model,
                           usage=SimpleNamespace(input_tokens=1000, output_tokens=500), stop_details=None)


def test_anthropic_streams_and_costs():
    client = FakeClient(["Light ", "sweeps."], message("Light sweeps."))
    chunks = []
    r = anthropic_api.AnthropicAdapter(client=client).complete(
        Request("f", "SYS", "P", "claude-opus-5-5", effort="low"), chunks.append)
    assert chunks == ["Light ", "sweeps."] and r.text == "Light sweeps."
    assert r.cost_usd == Decimal("0.014")  # 1000 * $4/M + 500 * $20/M
    assert client.seen["system"] == "SYS" and client.seen["messages"] == [{"role": "user", "content": "P"}]
    assert client.seen["output_config"] == {"effort": "low"}
    assert "temperature" not in client.seen


def test_anthropic_structured_output():
    client = FakeClient([], message('{"shots": []}'))
    r = anthropic_api.AnthropicAdapter(client=client).complete(Request("f", "s", "p", "claude-opus-5-5",
                                                                       schema=SCHEMA), None)
    assert r.data == {"shots": []}
    assert client.seen["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}


def test_anthropic_refusal_and_truncation():
    for msg, match in ((message("", stop="refusal"), "declined"), (message("half", stop="max_tokens"), "cut off")):
        with pytest.raises(LLMError, match=match):
            anthropic_api.AnthropicAdapter(client=FakeClient([], msg)).complete(Request("f", "s", "p", "m"), None)


def test_unknown_model_cost_is_unknown():
    assert anthropic_api.cost_of("some-other-model", 10, 10) is None
