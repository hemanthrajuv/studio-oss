# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static check of an LLM-written Blender script before it is sent to the sandbox (blender-blocking spec,
"Runs in a sandbox"; design, "Static check before running").

Defence in depth only: the sandbox (no network, read-only system, limits) is the boundary. The check is
deny by default at every level:

- syntax: only the AST node types a blocking script needs (no classes, no decorators, no async, no
  generators, no `global`, no `match`);
- imports: only `bpy`, `mathutils`, `math` and `random`, absolute, no `*`, and no denied bpy namespace;
- names: a name the script reads must be one it binds itself or a builtin on the safe list; `exec`,
  `eval`, `compile`, `open`, `__import__`, `getattr` and friends are refused wherever they appear;
- attributes: nothing starting with `_` (no dunder walks such as `().__class__.__bases__`), and none of
  the bpy namespaces that run code, load files or reach the network (`bpy.ops.wm`, `bpy.utils`,
  `bpy.app.driver_namespace`, `bpy.data.texts`, ...);
- strings: no dunder names in string constants (`x["__builtins__"]`).

`check()` returns every problem found; `ensure_allowed()` raises `ScriptRefused` naming the first.
"""
from __future__ import annotations

import ast
import dataclasses
import re

MAX_SCRIPT_BYTES = 64 * 1024

ALLOWED_MODULES = frozenset({"bpy", "mathutils", "math", "random"})

# Builtins a blocking script may read. Anything else it reads must be bound by the script itself.
SAFE_BUILTINS = frozenset({
    "abs", "all", "any", "bool", "chr", "dict", "divmod", "enumerate", "filter", "float", "format",
    "frozenset", "hasattr", "int", "isinstance", "iter", "len", "list", "map", "max", "min", "next", "ord",
    "pow", "print", "range", "repr", "reversed", "round", "set", "slice", "sorted", "str", "sum", "tuple",
    "zip", "None", "True", "False",
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError", "RuntimeError", "ZeroDivisionError",
    "AttributeError", "StopIteration",
})

# Refused wherever they appear, read or bound, with their own message.
FORBIDDEN_NAMES = frozenset({
    "__import__", "exec", "eval", "compile", "open", "getattr", "setattr", "delattr", "globals", "locals",
    "vars", "input", "breakpoint", "memoryview", "help", "exit", "quit", "type", "object", "super",
    "classmethod", "staticmethod", "property", "__builtins__", "__loader__", "__spec__", "bytearray",
    "bytes", "dir", "id", "callable", "issubclass",
})

# bpy (and other) attribute names that run code, read or write files outside the render, or reach
# the network. The render itself only needs scene, object, camera, material and render settings.
DENIED_ATTRIBUTES = frozenset({
    "wm", "script", "text", "texts", "preferences", "utils", "handlers", "driver_namespace", "app_template",
    "libraries", "addon_utils", "execfile", "python_file_run", "run_script", "url_open", "import_scene",
    "import_mesh", "import_image", "import_curve", "import_anim", "export_scene", "export_mesh",
    "export_anim", "save_mainfile", "save_as_mainfile", "open_mainfile", "read_homefile", "read_factory_settings",
    "external", "pack_all", "unpack_all", "save_as", "save_render",
    "addon_install", "addon_enable", "console", "sound", "system", "popen", "spawn", "fork", "socket",
    "subprocess", "environ", "file", "filepath_raw", "path_resolve", "keyconfigs", "drivers",
    "driver_add", "driver_remove", "expression",
})

ALLOWED_NODES: tuple[type[ast.AST], ...] = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For, ast.While, ast.If, ast.With,
    ast.withitem, ast.FunctionDef, ast.Return, ast.Pass, ast.Break, ast.Continue, ast.Import, ast.ImportFrom,
    ast.alias, ast.Name, ast.Load, ast.Store, ast.Del, ast.Delete, ast.Attribute, ast.Subscript, ast.Slice,
    ast.Call, ast.keyword, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.ListComp, ast.DictComp,
    ast.SetComp, ast.comprehension, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
    ast.arguments, ast.arg, ast.Lambda, ast.Starred, ast.JoinedStr, ast.FormattedValue, ast.Assert,
    ast.Try, ast.ExceptHandler, ast.Raise, ast.NamedExpr,
    ast.Add, ast.Sub, ast.Mult, ast.MatMult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd,
    ast.Not, ast.Invert, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In,
    ast.NotIn, ast.Is, ast.IsNot,
)

NODE_WORDS = {"ClassDef": "class definitions", "AsyncFunctionDef": "async functions", "Await": "await",
              "Yield": "generators (yield)", "YieldFrom": "generators (yield from)", "Global": "global",
              "Nonlocal": "nonlocal", "Match": "match statements", "AsyncFor": "async for",
              "AsyncWith": "async with", "GeneratorExp": "generator expressions",
              "TryStar": "except*", "TypeAlias": "type aliases"}

DUNDER = re.compile(r"__\w+__")


@dataclasses.dataclass(frozen=True)
class Problem:
    line: int
    rule: str        # syntax | size | import | name | attribute | string | node
    message: str

    def __str__(self) -> str:
        return f"{self.message} (line {self.line})" if self.line else self.message


class ScriptRefused(ValueError):
    def __init__(self, problems: list[Problem]):
        self.problems = problems
        super().__init__(str(problems[0]) if problems else "script refused")


def _bound_names(tree: ast.AST) -> set[str]:
    """Every name the script binds: assignments, loop and comprehension targets, functions, arguments,
    imports, `except ... as` and `with ... as`."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, ast.FunctionDef):
            out.add(node.name)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, ast.alias):
            out.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
    return out


def check(source: str) -> list[Problem]:
    """Every reason `source` may not run. An empty list means it passes the static check."""
    if len(source.encode("utf-8")) > MAX_SCRIPT_BYTES:
        return [Problem(0, "size", f"the script is over {MAX_SCRIPT_BYTES // 1024} KB")]
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as e:
        return [Problem(e.lineno or 0, "syntax", f"the script does not parse: {e.msg}")]
    problems: list[Problem] = []
    bound = _bound_names(tree)

    def add(node: ast.AST, rule: str, msg: str) -> None:
        problems.append(Problem(getattr(node, "lineno", 0), rule, msg))

    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            name = type(node).__name__
            add(node, "node", f"{NODE_WORDS.get(name, name)} are not allowed" if name in NODE_WORDS
                else f"{name} is not allowed")
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                _check_module(node, a.name, add)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                add(node, "import", "relative imports are not allowed")
                continue
            _check_module(node, node.module or "", add)
            for a in node.names:
                if a.name == "*":
                    add(node, "import", f"import * from {node.module} is not allowed")
                elif a.name.startswith("_") or a.name in DENIED_ATTRIBUTES:
                    add(node, "import", f"import of {node.module}.{a.name} is not allowed")
        elif isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                add(node, "node", "decorators are not allowed")
            if node.name.startswith("_"):
                add(node, "name", f"function name {node.name} is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                add(node, "name", f"{node.id} is not allowed")
            elif node.id.startswith("__"):
                add(node, "name", f"{node.id} is not allowed")
            elif isinstance(node.ctx, ast.Load) and node.id not in bound and node.id not in SAFE_BUILTINS:
                add(node, "name", f"{node.id} is not defined in the script or allowed")
        elif isinstance(node, ast.arg) and (node.arg.startswith("_") or node.arg in FORBIDDEN_NAMES):
            add(node, "name", f"argument name {node.arg} is not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                add(node, "attribute", f"attribute {node.attr} is not allowed")
            elif node.attr in DENIED_ATTRIBUTES:
                add(node, "attribute", f"{_dotted(node)} is not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            text = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            m = DUNDER.search(text)
            if m:
                add(node, "string", f"the string {m.group(0)!r} is not allowed")
    problems.sort(key=lambda p: (p.line, p.rule))
    return problems


def _check_module(node: ast.AST, dotted: str, add) -> None:
    parts = dotted.split(".")
    if parts[0] not in ALLOWED_MODULES:
        add(node, "import", f"import of {dotted} is not allowed (allowed: {', '.join(sorted(ALLOWED_MODULES))})")
        return
    for p in parts[1:]:
        if p.startswith("_") or p in DENIED_ATTRIBUTES:
            add(node, "import", f"import of {dotted} is not allowed")
            return


def _dotted(node: ast.Attribute) -> str:
    parts = [node.attr]
    cur: ast.AST = node.value
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))


def ensure_allowed(source: str) -> None:
    problems = check(source)
    if problems:
        raise ScriptRefused(problems)
