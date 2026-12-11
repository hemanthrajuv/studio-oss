# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 3.1 and 3.2: the policy registry, agent= in the gateway, authorize() and MCP annotations."""
import pytest
from sqlalchemy import text

from studio.agent import policy
from studio.agent.gate import UnknownAgentCall
from studio.db import tenant_session
from studio.llm import gateway
from studio.llm.base import Result
from studio.llm.fake import FAKE


@pytest.fixture(autouse=True)
def _fake():
    FAKE.reset()
    yield
    FAKE.reset()


def audit_rows(person, **where):
    sql = "select agent, via, tool, decision, reason, args from agent_calls"
    if where:
        sql += " where " + " and ".join(f"{k} = :{k}" for k in where)
    with tenant_session(person.company_id) as db:
        return [dict(r._mapping) for r in db.execute(text(sql + " order by at"), where)]


def test_design_policies_are_registered():
    design = {"copilot": ("propose", "none"), "mcp": ("token_scoped", "none"),
              "critique": ("none", "none"), "loglines": ("none", "none"), "patterns.suggest": ("none", "none"),
              "workflow.draft_template": ("none", "none"), "references.research": ("none", "search+fetch"),
              "workflow.step": ("run_scoped", "none"), "workflow.judge": ("run_scoped", "none"),
              "evals.judge": ("none", "none"), "auto_check.judge": ("none", "none")}
    for name, (writes, web) in design.items():
        p = policy.get(name)
        assert (p.writes, p.model_web_tools) == (writes, web), name
    assert any(n.startswith("writing.") for n in policy.POLICIES)
    for p in policy.POLICIES.values():
        assert p.group in policy.GROUPS
        if p.writes == "none":
            assert p.tools == (), f"{p.name} writes nothing, so it has no tools"
    assert policy.get("references.research").fetch_profiles == ("reference-image",)


def test_existing_features_map_to_agents():
    for feature in ("writing.premise", "writing.script_draft", "writing.script_revise", "writing.critique",
                    "writing.loglines", "preproduction.breakdown", "preproduction.card", "blocking.script",
                    "review.judge", "demo.write"):
        assert policy.agent_for(feature) in policy.POLICIES, feature
    assert policy.agent_for("writing.critique") == "critique"
    assert policy.agent_for("anything", "copilot") == "copilot"
    assert policy.agent_of_job("writing.critique") == "critique"
    assert policy.agent_of_job("mail.send") is None and policy.agent_of_job("gen.run") is None


def test_unknown_agent_is_refused_before_the_adapter(person):
    with pytest.raises(UnknownAgentCall, match="unknown_agent"):
        gateway.complete(feature="x.y", agent="ghost", system="s", prompt="p", model="m",
                         company_id=person.company_id)
    with pytest.raises(UnknownAgentCall):
        gateway.complete(feature="no.such.feature", system="s", prompt="p", model="m", company_id=person.company_id)
    assert FAKE.calls == []
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from model_calls")).scalar() == 0
    rows = audit_rows(person)
    assert [(r["agent"], r["decision"], r["via"]) for r in rows] == [
        ("ghost", "refused_policy", "inline"), ("no.such.feature", "refused_policy", "inline")]
    assert rows[1]["args"] == {"feature": "no.such.feature"}


def test_a_critique_answer_requesting_a_tool_is_refused_and_audited(person, monkeypatch):
    real = FAKE.complete

    def answering_with_a_tool(req, stream):
        r: Result = real(req, stream)
        r.tool_calls = [{"name": "projects.update", "kind": "write",
                         "args": {"project_id": "p1", "title": "Approved!", "api_key": "sk-should-not-show-0000"}}]
        return r

    monkeypatch.setattr(FAKE, "complete", answering_with_a_tool)
    r = gateway.complete(feature="writing.critique", system="s", prompt="the script", model="m",
                         company_id=person.company_id)
    assert r.text  # the answer itself is used; the tool request is not
    [refused] = audit_rows(person, decision="refused_policy")
    assert (refused["agent"], refused["via"], refused["tool"]) == ("critique", "inline", "projects.update")
    assert refused["reason"] == "critique may not call projects.update"
    assert refused["args"]["api_key"] == "[REDACTED:by_name]" and refused["args"]["title"] == "Approved!"
    [ran] = audit_rows(person, decision="ran")
    assert ran["agent"] == "critique" and ran["args"] == {"feature": "writing.critique", "model": "m"}


def test_authorize_decisions():
    a = policy.authorize
    assert a("copilot", "projects.list", "read") == "run"
    assert a("copilot", "tasks.move", "write") == "propose"
    assert a("copilot", "approve_quote", "spend") == "propose"
    assert a("mcp", "tasks.move", "write", {"read", "write"}) == "run"
    assert a("mcp", "tasks.move", "write", {"read"}) == "refuse"
    assert a("mcp", "approve_quote", "spend", {"read", "write"}) == "refuse"
    assert a("mcp", "approve_quote", "spend", {"read", "write", "generate"}) == "run"
    assert a("mcp", "projects.list", "read") == "run"
    assert a("critique", "projects.list", "read") == "refuse"  # no tools at all
    assert a("workflow.step", "x", "write") == "refuse"         # its tools come with the run scope (3.3)
    assert a("ghost", "projects.list", "read") == "refuse"
    with pytest.raises(ValueError):
        a("copilot", "x", "teleport")


def test_mcp_annotations():
    assert policy.mcp_annotations("read") == {"readOnlyHint": True, "destructiveHint": False}
    assert policy.mcp_annotations("write") == {"readOnlyHint": False, "destructiveHint": False}
    for kind in ("approve", "reject", "spend", "delete", "gate"):
        assert policy.mcp_annotations(kind) == {"readOnlyHint": False, "destructiveHint": True}, kind


def test_enforce_audits_only_refusals(person):
    assert policy.enforce("copilot", "tasks.move", "write", company_id=person.company_id, via="copilot") == "propose"
    assert policy.enforce("mcp", "approve_quote", "spend", scopes={"write"}, company_id=person.company_id,
                          via="mcp", args={"quote_id": "q1"}) == "refuse"
    [row] = audit_rows(person)
    assert (row["agent"], row["tool"], row["decision"]) == ("mcp", "approve_quote", "refused_policy")
    assert row["reason"] == "mcp may not spend with approve_quote"
