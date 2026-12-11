# SPDX-License-Identifier: AGPL-3.0-or-later
"""open-source-release 4.1: the authorisation matrix.

Every API route must have an entry in `studio.security.permission_map.PERMISSION_MAP`, and an entry must agree
with the route's `require()` dependency. Then every route is called as each of the seven roles (the client is a
member of the seeded project) and as the owner of another workspace, with minimal input: path ids from rows the
seed made (`_ID_TABLES`, else a fixed literal or a random id), an empty JSON body. A role the entry does not
allow must get 401, 403 or 404; a role it allows must not get 403, nor 404 "Project not found." (the project is
there and visible to it). Calls that end a session or delete shared rows run last, so earlier calls see the seed.
"""
import json
import re
import types
import uuid

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from sqlalchemy import text

import studio.main
from conftest import Person
from genshothelpers import scene_12b
from peoplehelpers import new_member, uid
from studio.db import owner_engine
from studio.people.permissions import PERMISSIONS, Role, holds
from studio.security.permission_map import PERMISSION_MAP

ROLES = [r.value for r in Role]          # owner … client
TEAM = [r for r in ROLES if r != "client"]
DENIED = {401, 403, 404}

# path parameter → tables to take a seeded id from (first with a row in the workspace wins)
_ID_TABLES = {
    "project_id": ["projects"], "shot_id": ["shots"], "take_id": ["takes"], "timeline_id": ["timelines"],
    "asset_id": ["project_assets", "assets"], "job_id": ["jobs"], "keyframe_id": ["keyframes"],
    "lock_id": ["character_locks"], "reference_id": ["shot_references", "reference_images"],
    "run_id": ["eval_runs", "workflow_runs"], "task_id": ["tasks", "label_tasks"],
    "template_id": ["project_templates", "workflow_templates"], "stage_id": ["project_stages"],
    "delivery_id": ["deliveries"], "pair_id": ["take_pairs"], "deliverable_id": ["client_deliverables"],
    "cluster_id": ["rejection_clusters"], "battle_id": ["arena_battles"], "critique_id": ["critiques"],
    "element_id": ["breakdown_elements"], "workflow_id": ["workflow_templates"], "quote_id": ["quotes"],
    "batch_id": ["batch_edits"], "voice_id": ["voices"], "line_id": ["voice_lines"],
    "comment_id": ["review_comments"], "monitor_id": ["eval_monitors"], "pool_id": ["arena_pools"],
    "thread_id": ["copilot_threads"], "action_id": ["copilot_actions"], "notification_id": ["notifications"],
    "nid": ["notifications"], "share_id": ["shares"], "invitation_id": ["invitations"],
    "track_id": ["music_tracks"], "clip_id": ["audio_clips"], "link_id": ["client_links"], "render_id": ["renders"],
    "output_id": ["delivery_outputs"], "upscale_id": ["clip_upscales"], "token_id": ["api_tokens"],
    "item_id": ["work_items", "label_items"], "trace_id": ["traces"], "version_id": ["company_prompt_versions"],
    "vid": ["company_prompt_versions"], "subject_id": ["shots"], "ref_id": ["shot_references"],
}
_LITERALS = {"kind": "keyframe", "key": "keyframe.still", "token": "not-a-token", "idx": "0", "index": "0",
             "n": "1", "side": "left", "op": "x", "fmt": "json", "name": "x", "agent": "copilot",
             "set_ref": "library:redteam", "ref": "library:x", "model_id": "mock:image", "provider_id": "mock",
             "entry_id": "x", "iid": "0", "fid": "0", "span_id": "0"}


def api_ops(routes=None, pre=""):
    for r in routes if routes is not None else studio.main.app.routes:
        if hasattr(r, "original_router"):  # FastAPI wraps included routers
            yield from api_ops(r.original_router.routes, pre + (r.include_context.prefix or ""))
        elif isinstance(r, APIRoute):
            for m in sorted(r.methods - {"HEAD"}):
                yield f"{m} {pre}{r.path}", r


def required(route) -> set[str]:
    out, stack = set(), list(route.dependant.dependencies)
    while stack:
        d = stack.pop()
        if getattr(d.call, "permission", None):
            out.add(d.call.permission)
        stack.extend(d.dependencies)
    return out


def unmapped() -> list[str]:
    return sorted(k for k, _ in api_ops() if k not in PERMISSION_MAP)


def test_every_route_is_in_the_permission_map_and_agrees_with_its_require():
    assert unmapped() == [], f"routes missing from PERMISSION_MAP: {unmapped()}"
    live = {k for k, _ in api_ops()}
    assert sorted(set(PERMISSION_MAP) - live) == [], "PERMISSION_MAP names routes that no longer exist"
    for k, r in api_ops():
        req, v = required(r), PERMISSION_MAP[k]
        if req:
            assert {v} == req, f"{k}: map says {v}, require() says {sorted(req)}"
        else:
            assert v in PERMISSIONS or v in ("public", "token", "guest", "self", "member", "team", "project"), k


def test_an_unmapped_route_fails_naming_it():
    router = APIRouter()

    @router.get("/api/zz-dummy-unmapped")
    def dummy():
        return {}

    studio.main.app.router.routes.extend(router.routes)
    try:
        assert unmapped() == ["GET /api/zz-dummy-unmapped"]
    finally:
        del studio.main.app.router.routes[-len(router.routes):]
    assert unmapped() == []


def _allowed(value: str, role: str) -> bool | None:
    """True/False for a role of the seeded workspace; None when the call says nothing about roles."""
    if value in ("public", "token"):
        return None
    if value == "guest":
        return False
    if value in ("self", "member", "project"):
        return True
    if value == "team":
        return role != "client"
    return holds(role, value)


def _order(key: str) -> tuple:
    m, path = key.split(" ", 1)
    ends = "/auth/signout" in path
    return (ends, m == "DELETE" and path.endswith("{project_id}"), m == "DELETE", path, m)


@pytest.fixture
def world(person):
    sc = scene_12b(person)
    people = {"owner": person}
    for role in ROLES[1:]:
        people[role] = new_member(person, role, f"{role.title()} Member")
    r = person.client.post(f"/api/projects/{sc.project_id}/members",
                           json={"user_id": uid(people["client"]), "role": "client"})
    assert r.status_code == 201, r.text
    spare = new_member(person, "artist", "Spare Member")      # the target of member-management routes
    outsider = Person(name="Outsider")
    assert outsider.signup().status_code == 201
    ids = {"user_id": uid(spare), "org_id": next(o["id"] for o in person.me["orgs"] if o["active"])}
    with owner_engine().connect() as c:
        cols = {t: set(c.execute(text("select column_name from information_schema.columns where table_name = :t"),
                                 {"t": t}).scalars()) for ts in _ID_TABLES.values() for t in ts}
        for param, tables in _ID_TABLES.items():
            for t in tables:
                if not {"id", "company_id"} <= cols.get(t, set()):
                    continue
                got = c.execute(text(f"select id from {t} where company_id = :c limit 1"),
                                {"c": person.company_id}).scalar()
                if got is not None:
                    ids[param] = str(got)
                    break
    ids["project_id"] = sc.project_id
    ids["shot_id"] = sc.shot_id
    return people, outsider, ids


def _url(path: str, ids: dict) -> tuple[str, bool]:
    """The path with its parameters filled in, and whether any came from the seeded workspace."""
    seeded = False

    def fill(m):
        nonlocal seeded
        name = m.group(1)
        if name in ids:
            seeded = True
            return ids[name]
        return _LITERALS.get(name, str(uuid.uuid4()))
    return re.sub(r"\{(\w+)(?::\w+)?\}", fill, path), seeded


# A refusal by a rule other than the role's permissions (the gate's named approver), so not a wrong 403.
BUSINESS_403 = {"not_approver"}


def _fake(schema: dict, defs: dict, depth: int = 0, ids: dict | None = None):
    """The smallest value a JSON schema accepts, so a body validates and the route's own access check runs.
    A field named like a seeded id gets that id (optional ones too: an empty project_id can mean company-wide,
    which needs a stronger permission); an enum gets its last value (for roles, the weakest)."""
    ids = ids or {}
    if "$ref" in schema:
        return _fake(defs[schema["$ref"].rsplit("/", 1)[-1]], defs, depth, ids)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            opts = [o for o in schema[key] if o.get("type") != "null"] or schema[key]
            return _fake(opts[0], defs, depth, ids)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][-1]
    if "default" in schema:
        return schema["default"]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        out = {k: ids[k] for k in props if k in ids}
        out.update({k: _fake(props[k], defs, depth + 1, ids) for k in schema.get("required", [])
                    if depth < 6 and k not in out})
        return out
    if t == "array":
        n = schema.get("minItems", 0)
        return [_fake(schema.get("items", {}), defs, depth + 1, ids) for _ in range(n)]
    if t == "string":
        fmt = schema.get("format")
        if fmt == "uuid":
            return str(uuid.uuid4())
        if fmt == "date-time":
            return "2026-01-01T00:00:00Z"
        if fmt == "date":
            return "2026-01-01"
        return "x" * max(1, schema.get("minLength", 1))
    if t == "integer":
        return max(1, schema.get("minimum", 1))
    if t == "number":
        return max(1.0, schema.get("minimum", 1.0))
    if t == "boolean":
        return False
    return None


def _schema(annotation) -> dict:
    from pydantic import TypeAdapter
    try:
        return TypeAdapter(annotation).json_schema()
    except Exception:
        return {}


def _body(route, ids):
    field = getattr(route, "body_field", None)
    if field is None:
        return None
    schema = _schema(field.field_info.annotation)
    return _fake(schema, schema.get("$defs", {}), ids=ids) if schema else {}


def _query(route, ids) -> dict:
    out = {}
    for q in route.dependant.query_params:
        if q.name in ids:
            out[q.name] = ids[q.name]
        elif q.field_info.is_required():
            schema = _schema(q.field_info.annotation)
            out[q.name] = _fake(schema, schema.get("$defs", {}), ids=ids)
    return out


def _call(person, method: str, url: str, route=None, ids=None):
    kw = {}
    if route is not None:
        kw["params"] = _query(route, ids or {})
    if method in ("POST", "PUT", "PATCH"):
        body = _body(route, ids or {}) if route is not None else None
        kw["json"] = body if body is not None else {}
    if route is not None and _streams(route):
        # An event stream stays open for a caller it lets in: take the status, read only a refusal's body.
        with person.client.stream(method, url, **kw) as r:
            text = r.read().decode() if r.status_code != 200 else ""
        return types.SimpleNamespace(status_code=r.status_code, text=text, json=lambda: json.loads(text or "{}"))
    return person.client.request(method, url, **kw)


def _error(r):
    try:
        return r.json().get("error")
    except Exception:
        return None


def _streams(route) -> bool:
    from sse_starlette.sse import EventSourceResponse
    return getattr(route, "response_class", None) is EventSourceResponse


def test_every_route_as_every_role_and_an_outsider(world):
    import time
    people, outsider, ids = world
    wrong, errors, slow = [], [], []
    routes = dict(api_ops())
    for key in sorted(PERMISSION_MAP, key=_order):
        value = PERMISSION_MAP[key]
        method, path = key.split(" ", 1)
        url, seeded = _url(path, ids)
        verdicts = {role: _allowed(value, role) for role in ROLES}
        # denied roles first, so an allowed call that changes things cannot hide a denial
        for role in sorted(ROLES, key=lambda r: bool(verdicts[r])):
            ok = verdicts[role]
            t0 = time.monotonic()
            try:
                r = _call(people[role], method, url, routes[key], ids)
            except Exception as e:  # the test client re-raises a server error; record it and go on
                errors.append(f"{key} as {role}: {type(e).__name__}: {e}")
                continue
            if time.monotonic() - t0 > 2:
                slow.append(f"{key} as {role}: {time.monotonic() - t0:.1f}s")
            if r.status_code >= 500:
                errors.append(f"{key} as {role}: {r.status_code}")
            elif ok is False and r.status_code not in DENIED:
                wrong.append(f"{key} as {role}: {r.status_code}, should be refused ({value})")
            elif ok and r.status_code == 403 and _error(r) in BUSINESS_403:
                pass
            elif ok and (r.status_code == 403 or (r.status_code == 404 and "Project not found" in r.text)):
                wrong.append(f"{key} as {role}: {r.status_code}, should be allowed ({value}) {r.text[:120]}")
        if seeded and value not in ("public", "token", "self"):
            try:
                r = _call(outsider, method, url, routes[key], ids)
            except Exception as e:
                errors.append(f"{key} as an outsider: {type(e).__name__}: {e}")
                continue
            if r.status_code not in DENIED and r.status_code < 500:
                wrong.append(f"{key} as an outsider: {r.status_code}, should be 403 or 404")
    print("slow calls:", slow)
    assert not wrong, f"{len(wrong)} wrong:\n" + "\n".join(wrong)
    assert not errors, f"{len(errors)} server errors:\n" + "\n".join(errors)
