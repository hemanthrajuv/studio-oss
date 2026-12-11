# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent tool catalogue: public API operations tagged `x-agent-tool`, read from the app's own OpenAPI
document (copilot-and-mcp; the copilot and the MCP server both use it, so no private path can exist).

A route opts in with

    @router.post("/tasks/{task_id}/move", openapi_extra={"x-agent-tool": {
        "name": "move_task", "kind": "write", "summary": "Move task {task_id} to {status}"}})

- `name`: the tool's name (unique; snake_case);
- `kind`: an agent-security tool kind (studio.agent.policy.KINDS): read, write, delete, approve, reject, gate,
  or spend (saying yes to a quote: only `approve_quote`);
- `summary`: the plain-words line an action card shows, formatted with the call's arguments;
- `quote` (optional, true): the operation creates a quote (spends nothing); the copilot shows its price and
  confirming it then calls `approve_quote`. `run_tool` (optional): the tool that starts work from a quote.

Tool input = path parameters + query parameters + the JSON body's properties, flattened into one object
(the dispatcher splits them again); output = the 2xx response schema. Never tag `/auth`, `/tokens`, `/copilot`,
`/members`, `/shares` or `/packs/reload` (tests/test_agent_tools.py fails if one appears).
"""
from __future__ import annotations

import copy
import dataclasses
import re
from typing import Any

from studio.agent.policy import KINDS

TAG = "x-agent-tool"
NEVER = ("/api/auth", "/api/tokens", "/api/copilot", "/api/members", "/api/shares", "/api/packs/reload",
         "/api/mcp", "/api/agent")
NAME = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


class CatalogueError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Tool:
    name: str
    kind: str
    summary: str
    method: str
    path: str
    description: str
    path_params: tuple[str, ...]
    query_params: tuple[str, ...]
    body_params: tuple[str, ...]
    has_body: bool
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    quote: bool = False
    run_tool: str | None = None

    def render_summary(self, args: dict[str, Any]) -> str:
        class Keep(dict):
            def __missing__(self, key):
                return "{" + key + "}"
        try:
            return self.summary.format_map(Keep({k: v for k, v in args.items() if not isinstance(v, (dict, list))}))
        except (ValueError, IndexError):
            return self.summary

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "summary": self.summary, "method": self.method,
                "path": self.path, "description": self.description, "quote": self.quote,
                "input_schema": self.input_schema, "output_schema": self.output_schema}


def _refs(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[1])
        for v in node.values():
            _refs(v, found)
    elif isinstance(node, list):
        for v in node:
            _refs(v, found)


def _rewrite(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: (v.replace("#/components/schemas/", "#/$defs/") if k == "$ref" and isinstance(v, str)
                    else _rewrite(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_rewrite(v) for v in node]
    return node


def _self_contained(schema: dict, components: dict) -> dict:
    """`schema` with every component it references copied into `$defs`."""
    seen: set[str] = set()
    todo: set[str] = set()
    _refs(schema, todo)
    while todo - seen:
        name = (todo - seen).pop()
        seen.add(name)
        _refs(components.get(name, {}), todo)
    out = _rewrite(copy.deepcopy(schema))
    if seen:
        out["$defs"] = {n: _rewrite(copy.deepcopy(components.get(n, {}))) for n in sorted(seen)}
    return out


def _resolve(schema: dict, components: dict) -> dict:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        return components.get(ref.rsplit("/", 1)[1], {})
    return schema


def _tool(method: str, path: str, op: dict, components: dict) -> Tool:
    tag = op[TAG]
    name, kind, summary = tag.get("name"), tag.get("kind"), tag.get("summary")
    if not isinstance(name, str) or not NAME.match(name):
        raise CatalogueError(f"{method} {path}: bad tool name {name!r}")
    if kind not in KINDS:
        raise CatalogueError(f"{name}: unknown kind {kind!r} (kinds: {', '.join(KINDS)})")
    if not summary:
        raise CatalogueError(f"{name}: needs a summary")
    if path.startswith(NEVER):
        raise CatalogueError(f"{name}: {path} may never be an agent tool")
    props: dict[str, Any] = {}
    required: list[str] = []
    path_params, query_params = [], []
    for p in op.get("parameters", []):
        if p.get("in") not in ("path", "query"):
            continue
        (path_params if p["in"] == "path" else query_params).append(p["name"])
        props[p["name"]] = {**p.get("schema", {}), **({"description": p["description"]} if p.get("description") else {})}
        if p.get("required"):
            required.append(p["name"])
    body_params: list[str] = []
    body = (op.get("requestBody") or {}).get("content", {}).get("application/json", {}).get("schema")
    if body is not None:
        resolved = _resolve(body, components)
        for k, v in (resolved.get("properties") or {}).items():
            if k in props:
                raise CatalogueError(f"{name}: body field {k!r} clashes with a parameter")
            props[k] = v
            body_params.append(k)
        if op.get("requestBody", {}).get("required"):
            required += [r for r in resolved.get("required", []) if r not in required]
    input_schema = _self_contained({"type": "object", "properties": props, "required": required,
                                    "additionalProperties": False}, components)
    output = None
    for code, resp in (op.get("responses") or {}).items():
        if str(code).startswith("2"):
            s = (resp.get("content") or {}).get("application/json", {}).get("schema")
            if s:
                output = _self_contained(s, components)
            break
    return Tool(name=name, kind=kind, summary=summary, method=method.upper(), path=path,
                description=(op.get("summary") or "") + ("\n\n" + op["description"] if op.get("description") else ""),
                path_params=tuple(path_params), query_params=tuple(query_params), body_params=tuple(body_params),
                has_body=body is not None, input_schema=input_schema, output_schema=output,
                quote=bool(tag.get("quote")), run_tool=tag.get("run_tool"))


def build(openapi: dict) -> dict[str, Tool]:
    components = (openapi.get("components") or {}).get("schemas") or {}
    tools: dict[str, Tool] = {}
    for path, item in (openapi.get("paths") or {}).items():
        for method, op in item.items():
            if not isinstance(op, dict) or TAG not in op:
                continue
            t = _tool(method, path, op, components)
            if t.name in tools:
                raise CatalogueError(f"tool {t.name!r} is tagged twice ({tools[t.name].path} and {path})")
            tools[t.name] = t
    return dict(sorted(tools.items()))


_cache: dict[int, dict[str, Tool]] = {}


def tools(app=None) -> dict[str, Tool]:
    """The catalogue of the running app (built once per app)."""
    if app is None:
        from studio.main import app as main_app
        app = main_app
    key = id(app)
    if key not in _cache:
        _cache[key] = build(app.openapi())
    return _cache[key]


def get(name: str, app=None) -> Tool | None:
    return tools(app).get(name)


def reset() -> None:
    _cache.clear()
