# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard: features decide by permission, never by comparing roles. Only studio/people may compare Role values.

A comparison is flagged when one side is `Role.<name>` or a role name string (alone or in a tuple, list
or set), and the other side is anything, e.g. `auth.role == "owner"`, `m.role in ("owner", "producer")`,
`role is Role.client`.
"""
import ast
import pathlib

from studio.people.permissions import ROLES

STUDIO = pathlib.Path(__file__).resolve().parents[1] / "studio"
ALLOWED = STUDIO / "people"
ROLE_NAMES = {r.value for r in ROLES}


def _is_role_value(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and isinstance(node.value, (ast.Name, ast.Attribute)):
        base = node.value.id if isinstance(node.value, ast.Name) else node.value.attr
        if base == "Role":
            return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value in ROLE_NAMES
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return bool(node.elts) and all(_is_role_value(e) for e in node.elts)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("frozenset", "set"):
        return bool(node.args) and _is_role_value(node.args[0])
    return False


def _mentions_role(node: ast.AST) -> bool:
    """The other operand looks like a role (a name or attribute containing 'role')."""
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and "role" in n.id.lower():
            return True
        if isinstance(n, ast.Attribute) and "role" in n.attr.lower():
            return True
    return False


def role_comparisons(source: str, filename: str = "<src>") -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source, filename)):
        if not isinstance(node, ast.Compare):
            continue
        operands = [node.left, *node.comparators]
        for i, op in enumerate(operands):
            others = operands[:i] + operands[i + 1:]
            explicit = isinstance(op, ast.Attribute) and _is_role_value(op)  # Role.x anywhere
            literal = _is_role_value(op) and any(_mentions_role(o) for o in others)
            if explicit or literal:
                found.append(f"{filename}:{node.lineno}: {ast.unparse(node)}")
                break
    return found


def scan(root: pathlib.Path, allowed: pathlib.Path | None) -> list[str]:
    out = []
    for path in sorted(root.rglob("*.py")):
        if allowed is not None and allowed in path.parents:
            continue
        out += role_comparisons(path.read_text(), str(path.relative_to(root.parent)))
    return out


def test_no_role_comparisons_outside_people():
    found = scan(STUDIO, ALLOWED)
    assert not found, ("Check a permission with require()/allows() instead of comparing roles:\n"
                       + "\n".join(found))


def test_planted_examples_are_caught(tmp_path):
    pkg = tmp_path / "studio"
    (pkg / "feature").mkdir(parents=True)
    (pkg / "people").mkdir()
    (pkg / "feature" / "bad.py").write_text(
        "from studio.people.permissions import Role\n"
        "def f(auth, m, role):\n"
        "    if auth.role == 'owner': pass\n"
        "    if m.role in ('owner', 'producer'): pass\n"
        "    if role is Role.client: pass\n"
        "    if Role.director != auth.workspace_role: pass\n")
    (pkg / "feature" / "fine.py").write_text(
        "def g(auth, kind):\n"
        "    if kind == 'owner': pass\n"  # not a role operand
        "    return allows(auth.role, 'content.edit')\n")
    (pkg / "people" / "ok.py").write_text("def h(role):\n    return role == 'client'\n")
    found = scan(pkg, pkg / "people")
    assert len(found) == 4, found
    assert all("bad.py" in f for f in found)
