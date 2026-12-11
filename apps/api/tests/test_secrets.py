# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 5.1 and 5.2: the secret registry, redact(), and the gateway's SecretInPrompt refusal."""
import pathlib
import secrets as pysecrets
import uuid

import pytest
from sqlalchemy import text

from jobhelpers import clear_queue, job_row, wait_for
from studio import secrets
from studio.agent.gate import SecretInPrompt
from studio.db import owner_engine, tenant_session
from studio.jobs.worker import Worker
from studio.llm import gateway
from studio.llm.fake import FAKE

ROOT = pathlib.Path(__file__).resolve().parents[3]

SAMPLES = {
    "private_key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234\n-----END RSA PRIVATE KEY-----",
    "studio_token": "stu_" + "a1B2" * 8,
    "anthropic_key": "sk-ant-api03-" + "x9Y8" * 10,
    "openai_key": "sk-proj-" + "Q7w6" * 8,
    "aws_access_key": "AKIA" + "IOSFODNN7EXAMPLE",
    "github_token": "ghp_" + "Zz09" * 10,
    "slack_token": "xoxb-1234567890-abcdefghij",
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
}


def test_each_pattern_kind_is_found_and_redacted():
    for kind, value in SAMPLES.items():
        line = f"note: {value} end"
        assert secrets.scan(line) == kind, kind
        clean = secrets.redact_text(line)
        assert value not in clean and f"[REDACTED:{kind}]" in clean, kind
    clean = secrets.redact_text("config: api_key = 9f8e7d6c5b4a3210 ok")
    assert clean == "config: api_key = [REDACTED:assignment] ok"


def test_assignment_needs_a_digit_so_dialogue_is_not_a_secret():
    assert secrets.scan('MARA: The password: "swordfish". Now open it.') is None
    assert secrets.scan("password = hunter2hunter2") == "assignment"


def test_redact_walks_structures_and_secret_like_keys():
    token = SAMPLES["studio_token"]
    out = secrets.redact({"args": [token, {"authorization": "Bearer abc", "token_id": "t-1", "n": 3}],
                          "title": "fine"})
    assert out == {"args": ["[REDACTED:studio_token]", {"authorization": "[REDACTED:by_name]", "token_id": "t-1",
                                                         "n": 3}], "title": "fine"}


def test_values_added_at_use_and_request_values():
    v = "plain-but-secret-" + pysecrets.token_hex(8)
    assert secrets.scan(f"x {v} y") is None
    secrets.add(v, "signing_key")
    try:
        assert secrets.scan(f"x {v} y") == "signing_key"
        assert secrets.redact_text(f"x {v} y") == "x [REDACTED:signing_key] y"
    finally:
        secrets.forget(v)
    session = pysecrets.token_urlsafe(24)
    t = secrets.request_values([(session, "session")])
    try:
        assert secrets.redact_text(session) == "[REDACTED:session]"
    finally:
        secrets.reset_request(t)
    assert secrets.redact_text(session) == session


def test_a_newly_saved_provider_key_is_redacted_afterwards():
    from studio.generation.providers import credentials
    key = "prov-" + pysecrets.token_hex(16)
    assert secrets.redact_text(f"error from provider: {key}") == f"error from provider: {key}"
    credentials.seal(key, uuid.uuid4(), "acme")  # what saving a workspace provider key does
    assert secrets.redact_text(f"error from provider: {key}") == "error from provider: [REDACTED:provider_key]"
    assert secrets.scan(key) == "provider_key"


def test_startup_values_include_the_signing_key(monkeypatch):
    from studio.config import get_settings
    s = get_settings()
    if s.secret_key and len(s.secret_key) >= secrets.registry.MIN_VALUE:
        assert secrets.scan(f"x{s.secret_key}x") == "signing_key"
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "tok" + pysecrets.token_hex(10) + "9")
    monkeypatch.setenv("STUDIO_FEATURE_KEY", "development")  # a setting, not a secret
    secrets.load_startup(force=True)
    import os
    assert secrets.scan("call with " + os.environ["SOME_SERVICE_TOKEN"]) == "env_secret"
    assert secrets.scan("the development build") is None


@pytest.fixture
def settings_from(monkeypatch):
    """Settings rebuilt from the environment the test sets (as in a container), restored afterwards."""
    from studio.config import get_settings

    def set_env(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        secrets.load_startup(force=True)
    yield set_env
    get_settings.cache_clear()
    secrets.load_startup(force=True)


def test_a_key_set_in_the_environment_keeps_its_own_label(settings_from):
    """Docker self-hosting passes STUDIO_SECRET_KEY and ANTHROPIC-style keys as environment variables; the
    environment scan must not relabel a value the settings already named."""
    key = "sk" + pysecrets.token_hex(24) + "7"
    provider = "pk" + pysecrets.token_hex(20) + "3"
    settings_from(STUDIO_SECRET_KEY=key, STUDIO_ANTHROPIC_API_KEY=provider)
    assert secrets.scan(f"x{key}x") == "signing_key"
    assert secrets.scan(f"y{provider}y") == "provider_key"


def _starter_texts():
    for p in sorted((ROOT / "packs").rglob("*")):
        if p.is_file() and p.suffix in (".yaml", ".yml", ".md", ".json", ".txt", ".fountain"):
            yield p, p.read_text(errors="replace")
    for p in (ROOT / "library" / "library.sql", ROOT / "apps" / "api" / "studio" / "seed.py"):
        if p.exists():
            yield p, p.read_text(errors="replace")
    for p in sorted((ROOT / "apps" / "api" / "tests" / "fixtures").rglob("*.fountain")):
        yield p, p.read_text(errors="replace")


def test_starter_packs_and_seed_scripts_raise_no_false_positive():
    seen = 0
    for path, body in _starter_texts():
        seen += 1
        for kind, rx in secrets.PATTERNS:
            m = rx.search(body)
            assert m is None, f"{path.relative_to(ROOT)} matches {kind}: {m.group(0)[:20]}..."
    assert seen > 10


# --- 5.2 SecretInPrompt --------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _fake():
    FAKE.reset()
    yield
    FAKE.reset()


def test_gateway_refuses_a_prompt_holding_a_secret(person):
    key = SAMPLES["anthropic_key"]
    with pytest.raises(SecretInPrompt) as e:
        gateway.complete(feature="writing.critique", system="s", prompt=f"notes: {key}", model="m",
                         company_id=person.company_id)
    assert e.value.kind == "anthropic_key" and key not in str(e.value) and e.value.no_retry
    assert FAKE.calls == []
    with tenant_session(person.company_id) as db:
        [mc] = db.execute(text("select ok, error, output_chars from model_calls")).all()
        [ac] = db.execute(text("select agent, decision, args, reason from agent_calls")).all()
    assert mc.ok is False and mc.error.startswith("secret_in_prompt") and mc.output_chars == 0
    assert (ac.agent, ac.decision, ac.args) == ("critique", "secret_refused",
                                                {"feature": "writing.critique", "kind": "anthropic_key"})


def test_a_key_pasted_into_the_script_fails_the_critique_job(person):
    from test_critique import SCRIPT, start_writing
    clear_queue()
    key = "sk-ant-api03-" + pysecrets.token_hex(20)
    project = person.project()
    vid = start_writing(person, project, body=SCRIPT + f"\n\nNOTE: our key is {key}\n")
    r = person.client.post(f"/api/projects/{project['id']}/versions/{vid}/critique", json={})
    assert r.status_code == 202, r.text
    job_id = uuid.UUID(r.json()["id"])
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"))
    row = job_row(person, job_id)
    assert row.state == "failed" and row.attempts == 1  # refused, not retried
    assert "secret_in_prompt" in row.error and key not in row.error
    assert FAKE.calls == []
    # no record Studio wrote about the call holds the key (the script itself is the person's text)
    with owner_engine().connect() as c:
        for table in ("model_calls", "agent_calls", "job_events", "jobs", "usage_events", "trace_spans", "traces"):
            n = c.execute(text(f"select count(*) from {table} t where t::text like :k"), {"k": f"%{key}%"}).scalar()
            assert n == 0, table
        decisions = c.execute(text("select decision from agent_calls where job_id = :j"), {"j": job_id}).scalars().all()
    assert decisions == ["secret_refused"]
    clear_queue()
