# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 3.3: under a workflow run, services refuse approvals, deletions, gate decisions and spend
beyond the budget (audited); draft versions are allowed."""
import types
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from studio.agent import policy, scope
from studio.agent.scope import RunScopeRefused
from studio.db import tenant_session
from studio.projects import gates
from studio.writing import docs
from studio.writing.models import WritingSettings


@pytest.fixture
def film(person):
    p = person.project("Run Scope")
    company, project = uuid.UUID(person.company_id), uuid.UUID(p["id"])
    with tenant_session(company) as db:
        db.add(WritingSettings(project_id=project, company_id=company, entry="idea", idea_text="An idea"))
        docs.ensure_writing_items(db, company, project)
    return company, project, uuid.UUID(person.me["user"]["id"])


def _calls(company):
    with tenant_session(company) as db:
        return db.execute(text("select agent, via, decision, tool, args, status_code from agent_calls "
                               "order by at")).mappings().all()


def test_approve_inside_a_run_is_refused_and_audited_while_a_draft_is_written(film):
    company, project, user = film
    run = uuid.uuid4()
    with scope.run_scope(company, run, step_kinds=("writing.premise",), budget_usd=2):
        with tenant_session(company) as db:
            it = docs.item(db, project, "premise")
            v = docs.add_version(db, it, "# Premise by the run", role="draft", by_model=True)
            vid = v.id
        with pytest.raises(RunScopeRefused) as e:
            with tenant_session(company) as db:
                docs.approve(db, docs.item(db, project, "premise"), docs.version(db, vid), user)
    assert e.value.status_code == 403 and e.value.error == "run_scope_refused"
    with tenant_session(company) as db:
        assert docs.version(db, vid).body.strip() == "# Premise by the run"
        assert docs.current_approval(db, docs.item(db, project, "premise").id) is None
    [row] = _calls(company)
    assert (row["agent"], row["via"], row["decision"], row["tool"], row["status_code"]) == (
        "workflow.step", "workflow", "refused_policy", "approve", 403)
    assert row["args"] == {"run_id": str(run), "target": str(vid)}


def test_outside_a_run_the_same_approval_works(film):
    company, project, user = film
    with tenant_session(company) as db:
        it = docs.item(db, project, "premise")
        v = docs.add_version(db, it, "# Premise", role="draft", by_user_id=user)
        docs.approve(db, it, v, user)
        assert docs.current_approval(db, it.id) is not None
        docs.unapprove(db, it, user)
    assert _calls(company) == []


def test_withdrawing_an_approval_and_gate_decisions_are_refused(film):
    company, project, user = film
    stage = types.SimpleNamespace(id=uuid.uuid4())
    with scope.run_scope(company, uuid.uuid4()):
        with pytest.raises(RunScopeRefused, match="decide a gate"):
            gates.pass_gate(None, None, None, stage)
        with pytest.raises(RunScopeRefused):
            gates.reopen_gate(None, None, None, stage, "redo")
        with pytest.raises(RunScopeRefused):
            with tenant_session(company) as db:
                docs.unapprove(db, docs.item(db, project, "premise"), user)
        for action in ("delete", "reject"):
            with pytest.raises(RunScopeRefused):
                scope.check(action)
    assert [r["tool"] for r in _calls(company)] == ["gate", "gate", "reject", "delete", "reject"]


def test_spend_within_the_budget_runs_and_beyond_it_is_refused(film):
    company, _project, _user = film
    with scope.run_scope(company, uuid.uuid4(), budget_usd="5.00") as s:
        scope.check("spend", amount=Decimal("3.00"))
        scope.check("spend", amount=Decimal("2.00"))
        assert s.spent_usd == Decimal("5.00")
        with pytest.raises(RunScopeRefused, match="above its budget of 5.00 USD"):
            scope.check("spend", amount=Decimal("0.01"))
        assert s.spent_usd == Decimal("5.00")
    [row] = _calls(company)
    assert row["tool"] == "spend" and row["args"]["asked"] == "0.01" and row["args"]["limit"] == "5.00"


def test_the_scope_ends_with_the_run_and_unknown_actions_fail_loudly():
    with scope.run_scope(uuid.uuid4(), uuid.uuid4()):
        assert scope.current() is not None
    assert scope.current() is None
    scope.check("approve")  # no run: nothing to refuse
    with pytest.raises(ValueError):
        scope.check("launch")


def test_the_workflow_policy_is_run_scoped_and_refuses_decisions():
    assert policy.POLICIES["workflow.step"].writes == "run_scoped"
    for kind in ("approve", "reject", "delete", "gate", "spend"):
        assert policy.authorize("workflow.step", "x", kind) == "refuse"
