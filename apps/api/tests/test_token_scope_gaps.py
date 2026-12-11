# SPDX-License-Identifier: AGPL-3.0-or-later
"""Follow-up to copilot-and-mcp: a token never does more than its scopes, even where a handler calls allows()
directly, and a project-bound token sees nothing of other projects (lists included)."""
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import make_quote
from genshothelpers import pass_gate_d, scene_12b, set_models
from projecthelpers import stage
from studio.db import owner_engine
from studio.generation import presets
from studio.generation.providers import registry
from studio.people import permissions
from studio.people.permissions import REQUEST_GRANTS, allows
from test_tasks import task
from tokenhelpers import bearer, issue
from videotakehelpers import keyframe

ALL = ("read", "write", "generate", "review")


# --- allows() honours the token's scopes ---------------------------------------------------------------

def test_allows_is_narrowed_by_token_scopes_with_default_deny():
    from studio.main import app  # noqa: F401  (registers permissions and installs the token check)
    assert allows("owner", "tasks.edit") and allows("owner", "gates.approve") and allows("owner", "stages.edit")
    reset = REQUEST_GRANTS.set({"scopes": frozenset({"read", "write"})})
    try:
        assert allows("owner", "tasks.edit")          # write
        assert not allows("owner", "gates.approve")   # review scope missing
        assert not allows("owner", "generation.run")  # generate scope missing
        assert not allows("owner", "stages.edit")     # never for tokens
        assert not allows("artist", "content.approve")  # the role still decides first
        name = permissions.register("test.unmapped_allows", ("owner",), "unmapped")
        try:
            assert allows("owner", name) is False     # unmapped: default deny
        finally:
            permissions.PERMISSIONS.pop(name)
            permissions.DESCRIPTIONS.pop(name)
    finally:
        REQUEST_GRANTS.reset(reset)
    assert allows("owner", "stages.edit")  # outside a token request nothing changes


def test_read_only_token_cannot_move_a_task_or_pass_a_gate(person):
    p = person.project("Gated")
    t = task(person, p)
    target = stage(person, p["id"], "review")
    ro = bearer(issue(person, scopes=("read",))["value"])
    r = ro.post(f"/api/tasks/{t['id']}/move", json={"stage_id": target["id"]})
    assert r.status_code == 403, r.text
    assert r.json().get("scope") == "write" or "write" in r.text, r.text
    gate = stage(person, p["id"], "premise")
    r = ro.post(f"/api/projects/{p['id']}/stages/{gate['id']}/pass", json={})
    assert r.status_code in (403, 404, 405), r.text
    assert r.status_code != 200


def test_write_token_cannot_edit_stage_gates_through_a_direct_allows_check(person):
    p = person.project("Stages")
    s = stage(person, p["id"], "premise")
    rw = bearer(issue(person, scopes=("read", "write"))["value"])
    assert rw.patch(f"/api/projects/{p['id']}/stages/{s['id']}", json={"name": "Idea"}).status_code == 200
    r = rw.patch(f"/api/projects/{p['id']}/stages/{s['id']}", json={"gate": None})
    assert r.status_code == 403, r.text
    assert person.client.get(f"/api/projects/{p['id']}/stages").json()  # the app still works


def test_write_token_desk_offers_no_gate_approvals(person):
    p = person.project("Desk")
    full = bearer(issue(person, scopes=ALL)["value"]).get(f"/api/projects/{p['id']}/desk").json()
    rw = bearer(issue(person, scopes=("read", "write"))["value"]).get(f"/api/projects/{p['id']}/desk").json()
    assert full["stage"] == rw["stage"]
    assert "budget_warning" in rw


# --- project-bound tokens ---------------------------------------------------------------------------------

def test_project_list_shows_only_the_bound_project(person):
    a, b = person.project("A"), person.project("B")
    bound = bearer(issue(person, project_id=a["id"])["value"])
    assert [x["id"] for x in bound.get("/api/projects").json()] == [a["id"]]
    unbound = bearer(issue(person)["value"])
    assert {a["id"], b["id"]} <= {x["id"] for x in unbound.get("/api/projects").json()}
    r = bound.post("/api/projects", json={"title": "Escape"})
    assert r.status_code == 403


def test_bound_token_cannot_use_cross_project_lists(person):
    a = person.project("A")
    bound = bearer(issue(person, scopes=ALL, project_id=a["id"])["value"])
    for path in ("/api/traces", "/api/me/tasks", "/api/me/usage", "/api/notifications", "/api/evals/runs",
                 "/api/feedback/clusters", "/api/agent/calls"):
        r = bound.get(path)
        assert r.status_code in (403, 404), (path, r.status_code)
        if r.status_code == 403 and r.headers.get("content-type", "").startswith("application/json"):
            assert r.json().get("error") in ("project_bound", None, "token_denied", "missing_scope"), (path, r.text)
    assert bound.get("/api/agent/tools").status_code == 200
    assert bound.get("/api/tokens/whoami").status_code == 200


@pytest.fixture
def other_project_things(person):
    registry.reset()
    presets.sync()
    set_models(person)
    sc = scene_12b(person, person.project("B")["id"])
    pass_gate_d(person, sc.project_id)
    kid = keyframe(person, sc.project_id, sc.shot_id, choose=False)
    qid = make_quote(person, sc.project_id)
    with owner_engine().begin() as c:
        tid = c.execute(text("insert into traces (company_id, project_id, kind, title) values (:c, :p, 'step', 't') "
                             "returning id"), {"c": person.company_id, "p": sc.project_id}).scalar()
    yield {"project": sc.project_id, "shot": sc.shot_id, "keyframe": kid, "quote": str(qid), "trace": str(tid)}
    registry.reset()


def test_bound_token_gets_404_for_another_projects_items(person, other_project_things):
    o = other_project_things
    a = person.project("A")
    bound = bearer(issue(person, scopes=ALL, project_id=a["id"])["value"])
    full = bearer(issue(person, scopes=ALL)["value"])
    paths = [f"/api/projects/{o['project']}", f"/api/shots/{o['shot']}", f"/api/shots/{o['shot']}/keyframes",
             f"/api/keyframes/{o['keyframe']}", f"/api/quotes/{o['quote']}", f"/api/traces/{o['trace']}",
             f"/api/review/keyframe/{o['keyframe']}", f"/api/review/keyframe/{o['keyframe']}/comments",
             f"/api/shots/{o['shot']}/takes", f"/api/projects/{o['project']}/shots"]
    for path in paths:
        assert full.get(path).status_code == 200, (path, full.get(path).text)
        assert bound.get(path).status_code == 404, (path, bound.get(path).status_code)
    writes = [("post", f"/api/review/keyframe/{o['keyframe']}/verdict", {"verdict": "approved"}),
              ("post", f"/api/review/keyframe/{o['keyframe']}/comments", {"body": "x"}),
              ("post", f"/api/quotes/{o['quote']}/accept", {}),
              ("post", f"/api/shots/{o['shot']}/keyframes/quote", {"count": 1}),
              ("patch", f"/api/shots/{o['shot']}", {"action": "x"})]
    for method, path, body in writes:
        r = getattr(bound, method)(path, json=body)
        assert r.status_code == 404, (path, r.status_code, r.text)
    assert uuid.UUID(o["quote"])
