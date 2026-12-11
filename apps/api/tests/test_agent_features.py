# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 3.1 guard rail: every feature any code passes to the model gateway maps to an agent policy.

Unknown agents are refused at runtime (deny by default), so a call site whose feature has no policy fails
the moment it runs. This test finds every `ctx.llm(...)` and `gateway.complete(...)` in studio/ by walking
the syntax tree, resolves the feature (a literal, a module constant such as `service.JOB`, or a listed
dynamic site), and asserts each one resolves to a policy; it does the same for the web e2e seeds.
"""
import ast
import importlib
import pathlib
import re

from studio.agent import policy

API = pathlib.Path(__file__).resolve().parents[1]
STUDIO = API / "studio"
WEB_E2E = API.parent / "web" / "e2e"

# Call sites whose feature is a parameter, with the values that reach them. A new dynamic site must be
# listed here (with its values) or the walk below fails.
DYNAMIC: dict[str, tuple[str, ...] | None] = {
    "studio/writing/script.py::_write": ("DRAFT", "REVISE"),  # module constants, resolved below
    "studio/jobs/context.py::llm": None,  # JobContext.llm passes its caller's feature through
    "studio/learning/evals.py::score": ("FEATURE",),  # `feature` defaults to FEATURE; callers keep it
    "studio/agent/redteam_online.py::run_case": None,  # agent=agent_of(case); checked in test_redteam_online
}


def _module(path: pathlib.Path):
    rel = path.relative_to(API).with_suffix("")
    return importlib.import_module(".".join(rel.parts))


def _calls(tree: ast.AST):
    """(call, enclosing function name) for each model call in a module."""
    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                f = child.func
                if f.attr == "llm" or (f.attr == "complete" and isinstance(f.value, ast.Name)
                                       and f.value.id == "gateway"):
                    yield child, fn
            yield from walk(child, name)
    yield from walk(tree, None)


def _resolve(node: ast.AST, scope: dict):
    """The value of a literal, a name or a dotted attribute (service.JOB) in a module's scope, else None.
    Nothing is executed: only constants and attribute lookups are followed."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return scope.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, scope)
        return getattr(base, node.attr, None) if base is not None else None
    return None


def _arg(call: ast.Call, name: str, pos: int | None):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    if pos is not None and len(call.args) > pos:
        return call.args[pos]
    return None


def call_sites():
    """[(where, feature or None, agent or None)] for every model call in studio/."""
    out, unresolved = [], []
    for path in sorted(STUDIO.rglob("*.py")):
        src = path.read_text()
        if ".llm(" not in src and "gateway.complete(" not in src:
            continue
        mod = None
        for call, fn in _calls(ast.parse(src)):
            where = f"{path.relative_to(API)}::{fn}"
            values = {}
            for key, pos in (("feature", 0), ("agent", None)):
                node = _arg(call, key, pos)
                if node is None:
                    values[key] = None
                    continue
                mod = mod or _module(path)
                v = _resolve(node, vars(mod))
                if isinstance(v, str):
                    values[key] = v
                elif where in DYNAMIC:
                    values[key] = DYNAMIC[where]
                else:
                    values[key] = None
                    unresolved.append(f"{where}: {ast.unparse(node)}")
            feats = values["feature"]
            if isinstance(feats, tuple):
                for const in feats:
                    out.append((where, getattr(mod, const), values["agent"]))
            elif feats is not None or values["agent"] is not None:
                out.append((where, feats, values["agent"]))
    assert not unresolved, ("model calls whose feature cannot be resolved; use a module constant or list the "
                            f"site in DYNAMIC: {unresolved}")
    return out


def test_every_call_site_in_studio_maps_to_a_policy():
    sites = call_sites()
    features = {f for _, f, _ in sites if f}
    # the walk really finds the known callers (guards against the walk silently matching nothing)
    assert {"writing.premise", "writing.loglines", "writing.critique", "writing.script_draft",
            "writing.script_revise", "preproduction.breakdown", "preproduction.card", "references.research",
            "blocking.script", "review.judge", "demo.write"} <= features, features
    missing = [(where, f, a) for where, f, a in sites if policy.agent_for(f or "", a) not in policy.POLICIES]
    assert not missing, f"model calls with no agent policy (add the feature to FEATURE_AGENTS): {missing}"


def test_web_e2e_seeds_map_to_a_policy():
    feats = set()
    for path in sorted(WEB_E2E.rglob("*.ts")) if WEB_E2E.exists() else ():
        feats |= set(re.findall(r"gateway\.complete\(\s*feature=[\"']([A-Za-z0-9_.]+)", path.read_text()))
    assert "e2e.seed" in feats or not WEB_E2E.exists()
    for f in feats:
        assert policy.agent_for(f) in policy.POLICIES, f


def test_every_mapped_feature_names_a_real_policy():
    for feature, agent in policy.FEATURE_AGENTS.items():
        assert agent in policy.POLICIES, (feature, agent)


def test_unknown_features_are_still_refused():
    assert policy.agent_for("no.such.feature") not in policy.POLICIES


def test_the_people_e2e_seed_call_runs(person):
    """The call apps/web/e2e/people.spec.ts makes to seed a model call (people-and-roles 5.5)."""
    from sqlalchemy import text

    from studio.db import tenant_session
    from studio.llm import gateway
    gateway.complete(feature="e2e.seed", system="You are a test.", prompt="Say hello.", model="fake-model",
                     company_id=person.company_id, user_id=person.me["user"]["id"])
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select feature, ok from model_calls")).one() == ("e2e.seed", True)
        assert db.execute(text("select agent, decision from agent_calls")).one() == ("demo", "ran")
