# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 5.3: redaction wired into traces, agent_calls, job events, the API error handler and logs.

Seeded secrets travel through every place an agent run leaves a record (a model call whose provider error
echoes a key, a job whose progress and failure carry a secret, a tool call with a token in its arguments,
a trace span written through the ORM, an API error echoing its input, a log line); then every text and
jsonb column of every table, and every captured log line, is scanned for the values.
"""
import logging
import secrets as pysecrets
import uuid

import pytest
from sqlalchemy import text

from jobhelpers import clear_queue, enqueue, job_row, wait_for
from studio import secrets
from studio.agent import policy
from studio.db import owner_engine, tenant_session
from studio.jobs.registry import handler
from studio.jobs.worker import Worker
from studio.llm import LLMError, gateway
from studio.llm.fake import FAKE

KIND = "test.agentsec.leaky"
LEAK: dict[str, str] = {}  # the secret the job picks up while running (not in its stored input)


@handler(KIND, pool="llm", max_attempts=1)
def _leaky_job(ctx):
    ctx.progress(f"using key {LEAK['k']}")
    ctx.llm("demo.write", "s", "a quiet prompt", "m")
    raise RuntimeError(f"provider said: bad credentials {LEAK['k']}")


@pytest.fixture
def seeded():
    from studio.generation.providers import credentials
    provider_key = "prov-" + pysecrets.token_hex(16)
    credentials.seal(provider_key, uuid.uuid4(), "acme")  # a saved workspace key
    signing = "sig-" + pysecrets.token_hex(16)
    secrets.add(signing, "signing_key")
    token = "stu_" + pysecrets.token_hex(16)  # recognised by pattern only
    yield {"provider_key": provider_key, "signing": signing, "token": token}
    secrets.forget(signing)
    FAKE.reset()


def test_no_record_or_log_line_holds_a_secret(person, seeded, caplog):
    caplog.set_level(logging.DEBUG)
    values = list(seeded.values())
    cid = person.company_id

    # a model call whose provider error echoes the key
    FAKE.reply("demo.write", error=f"401 invalid x-api-key {seeded['provider_key']}")
    with pytest.raises(LLMError):
        gateway.complete(feature="demo.write", system="s", prompt="p", model="m", company_id=cid)
    FAKE.reset()

    # a job whose progress and failure carry a secret
    clear_queue()
    LEAK["k"] = seeded["signing"]
    job_id = enqueue(person, KIND, {})
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"))
    assert job_row(person, job_id).state == "failed"
    clear_queue()

    # an MCP tool call with a token in its arguments, refused by policy
    policy.enforce("mcp", "projects.update", "write", company_id=cid, via="mcp", scopes=(),
                   args={"title": f"use {seeded['token']}", "note": seeded["provider_key"]})

    # a trace span written through the ORM (the tracer's path)
    from studio.learning.models import Trace, TraceSpan
    with tenant_session(cid) as db:
        tr = Trace(company_id=uuid.UUID(cid), kind="demo", title=f"run with {seeded['signing']}")
        db.add(tr)
        db.flush()
        trace_id = tr.id
        db.add(TraceSpan(company_id=uuid.UUID(cid), trace_id=tr.id, kind="llm", name="demo.write",
                         input_excerpt=f"prompt {seeded['token']}", output_excerpt=seeded["provider_key"],
                         error=f"failed {seeded['signing']}", refs={"k": seeded["provider_key"]}))

    # an API error that echoes its input
    r = person.client.put("/api/agents/limits", json={"scope": "agent", "ref": "critique",
                                                      "calls_per_minute": seeded["provider_key"]})
    assert r.status_code == 422
    assert not any(v in r.text for v in values), r.text
    r = person.client.put("/api/agents/switches/" + seeded["signing"], json={"paused": True})
    assert r.status_code == 404 and seeded["signing"] not in r.text

    # a log line
    logging.getLogger("studio.test").warning("connecting with %s and %s", seeded["provider_key"], seeded["token"])

    # scan every text and jsonb column of every table
    found = []
    with owner_engine().connect() as c:
        cols = c.execute(text(
            "select table_name, column_name from information_schema.columns c join information_schema.tables t "
            "using (table_schema, table_name) where table_schema = 'public' and t.table_type = 'BASE TABLE' "
            "and data_type in ('text', 'jsonb', 'json', 'character varying', 'ARRAY')")).all()
        for table, col in cols:
            for v in values:
                n = c.execute(text(f'select count(*) from "{table}" where "{col}"::text like :v'),
                              {"v": f"%{v}%"}).scalar()
                if n:
                    found.append((table, col, v[:6]))
    assert not found, found
    assert len(cols) > 100

    # and every captured log line
    for rec in caplog.records:
        line = rec.getMessage() + (rec.exc_text or "")
        assert not any(v in line for v in values), line

    # the records are there, redacted
    with tenant_session(cid) as db:
        span = db.execute(text("select input_excerpt, output_excerpt, error, refs from trace_spans "
                               "where trace_id = :t"), {"t": trace_id}).one()
        # the jobs above recorded their own spans through learning-loop's tracer; the scan covered them too
        assert db.execute(text("select count(*) from trace_spans where trace_id <> :t"), {"t": trace_id}).scalar()
        assert span.input_excerpt == "prompt [REDACTED:studio_token]"
        assert span.output_excerpt == "[REDACTED:provider_key]" and span.refs == {"k": "[REDACTED:provider_key]"}
        err = db.execute(text("select error from model_calls where error like '401%'")).scalar()
        assert err == "401 invalid x-api-key [REDACTED:provider_key]"
        args = db.execute(text("select args from agent_calls where tool = 'projects.update'")).scalar()
        assert args == {"title": "use [REDACTED:studio_token]", "note": "[REDACTED:provider_key]"}
        progress = db.execute(text("select payload from job_events where job_id = :j and kind = 'progress'"),
                              {"j": job_id}).scalar()
        assert progress["message"] == "using key [REDACTED:signing_key]"
