# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp 3.1: the agent tool catalogue is built from x-agent-tool tags on public API operations."""
import pytest

from studio.agent import catalogue
from tokenhelpers import bearer, issue

REQUIRED = {
    # projects and desk
    "list_projects", "get_project", "create_project", "project_desk",
    # script
    "get_writing", "list_versions", "get_version", "draft_premise", "draft_script", "revise_script", "approve_version",
    # shots
    "list_shots", "get_shot", "update_shot",
    # keyframes
    "generate_keyframes", "generate_final_keyframe", "list_keyframes", "get_keyframe",
    # takes
    "animate_shot", "list_takes", "get_take",
    # quotes
    "get_quote", "approve_quote",
    # review
    "get_review", "review_verdict", "review_queue", "list_comments", "add_comment",
}
EXCLUDED = ("/api/auth", "/api/tokens", "/api/copilot", "/api/members", "/api/shares", "/api/packs/reload")


@pytest.fixture(scope="module")
def openapi():
    from fastapi.testclient import TestClient

    from studio.main import app
    return TestClient(app).get("/api/openapi.json").json()


def test_every_tool_maps_to_an_operation_in_the_public_openapi(openapi):
    tools = catalogue.tools()
    assert tools
    for t in tools.values():
        op = openapi["paths"].get(t.path, {}).get(t.method.lower())
        assert op is not None, f"{t.name}: {t.method} {t.path} is not in /api/openapi.json"
        assert op["x-agent-tool"]["name"] == t.name
    assert catalogue.build(openapi).keys() == tools.keys()  # the published document alone rebuilds it


def test_the_required_set_exists():
    missing = REQUIRED - set(catalogue.tools())
    assert not missing, missing


def test_excluded_paths_never_appear(openapi):
    for t in catalogue.tools().values():
        assert not t.path.startswith(EXCLUDED), t.path
    bad = {"paths": {"/api/members/{user_id}": {"delete": {"x-agent-tool": {
        "name": "remove_member", "kind": "delete", "summary": "Remove"}, "responses": {}}}}}
    with pytest.raises(catalogue.CatalogueError, match="may never be an agent tool"):
        catalogue.build(bad)


def test_kinds_and_spending():
    tools = catalogue.tools()
    assert tools["approve_quote"].kind == "spend"
    assert [n for n, t in tools.items() if t.kind == "spend"] == ["approve_quote"]
    assert {n for n, t in tools.items() if t.quote} == {"generate_keyframes", "generate_final_keyframe", "animate_shot"}
    assert tools["review_verdict"].kind == "approve" and tools["list_shots"].kind == "read"


def test_input_schema_flattens_parameters_and_body():
    t = catalogue.tools()["move_task"]
    assert t.path_params == ("task_id",) and "stage_id" in t.body_params
    assert set(t.input_schema["properties"]) >= {"task_id", "stage_id"}
    assert "task_id" in t.input_schema["required"] and t.input_schema["type"] == "object"
    assert t.render_summary({"task_id": "T1", "stage_id": "S2"}) == "Move task T1 to stage S2"
    s = catalogue.tools()["search_packs"]
    assert s.query_params[0] == "q" and "q" in s.input_schema["required"]


def test_bad_tags_are_refused():
    def doc(tag):
        return {"paths": {"/api/x": {"get": {"x-agent-tool": tag, "responses": {}}}}}
    with pytest.raises(catalogue.CatalogueError, match="unknown kind"):
        catalogue.build(doc({"name": "do_x", "kind": "launch", "summary": "x"}))
    with pytest.raises(catalogue.CatalogueError, match="bad tool name"):
        catalogue.build(doc({"name": "Do X", "kind": "read", "summary": "x"}))


def test_get_agent_tools_for_a_person_and_a_token(person):
    r = person.client.get("/api/agent/tools")
    assert r.status_code == 200
    by = {t["name"]: t for t in r.json()}
    assert by["list_shots"]["decision"] == "run" and by["move_task"]["decision"] == "propose"
    assert by["approve_quote"]["decision"] == "propose"
    ro = bearer(issue(person, scopes=("read",))["value"]).get("/api/agent/tools")
    assert ro.status_code == 200
    assert {t["kind"] for t in ro.json()} == {"read"}
    full = bearer(issue(person, scopes=("read", "write", "generate"))["value"]).get("/api/agent/tools").json()
    assert {t["name"]: t["decision"] for t in full}["approve_quote"] == "run"


def test_the_tagging_example_in_the_docs_is_a_real_route():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[3]
    doc = (root / "docs" / "technical.md").read_text()
    section = doc.split("### Making an operation an agent tool", 1)[1]
    snippet = re.search(r"```python\n(.*?)\n```", section, re.S).group(1).strip()
    source = (root / "apps" / "api" / "studio" / "projects" / "tasks.py").read_text()
    assert snippet in source
    assert "move_task" in catalogue.tools()
