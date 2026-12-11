# SPDX-License-Identifier: AGPL-3.0-or-later
"""ComfyUI workflow templates: an API-format graph plus `bindings` that say where a request's values go.

    {
      "name": "qwen-image", "label": "Qwen-Image", "kind": "image", "operation": "image.generate",
      "max_refs": 0, "default_gpu_seconds": 40,
      "defaults": {"width": 1328, "height": 1328},
      "graph": { "3": {"class_type": "KSampler", "inputs": {...}}, ... },
      "bindings": {
        "prompt":     [{"node": "6", "input": "text"}],
        "negative":   [{"node": "7", "input": "text"}],
        "seed":       [{"node": "3", "input": "seed"}],
        "width":      [{"node": "5", "input": "width"}],
        "height":     [{"node": "5", "input": "height"}],
        "length":     [{"node": "40", "input": "length", "unit": "frames", "multiple": 4, "offset": 1}],
        "fps":        [{"node": "50", "input": "fps"}],
        "references": [{"node": "20", "input": "image"}, {"node": "21", "input": "image", "optional": true}],
        "mask":       [{"node": "30", "input": "image"}],
        "params":     {"steps": [{"node": "3", "input": "steps"}]},
        "output":     {"node": "9", "kind": "image"}
      }
    }

Reference slots are filled in order. A slot marked optional that gets no reference receives the first
reference again, so the graph stays valid; a template with more required slots than references refuses
the request. `length` in frames is seconds × fps rounded to `multiple`, plus `offset` (Wan wants 4n+1).
"""
from __future__ import annotations

import copy
import functools
import json
import pathlib
from typing import Any

from pydantic import BaseModel, Field

from studio.generation.providers.contract import GenRequest

WORKFLOWS = pathlib.Path(__file__).with_name("workflows")
SCALARS = ("prompt", "negative", "seed", "width", "height", "length", "fps")


class TemplateError(ValueError):
    pass


class Target(BaseModel):
    node: str
    input: str
    unit: str | None = None  # length: "frames" or "seconds" (default seconds)
    multiple: int = 1
    offset: int = 0
    optional: bool = False


class Output(BaseModel):
    node: str
    kind: str = "image"


class Bindings(BaseModel):
    prompt: list[Target] = []
    negative: list[Target] = []
    seed: list[Target] = []
    width: list[Target] = []
    height: list[Target] = []
    length: list[Target] = []
    fps: list[Target] = []
    references: list[Target] = []
    mask: list[Target] = []
    params: dict[str, list[Target]] = {}
    output: Output


class Template(BaseModel):
    name: str
    label: str = ""
    kind: str
    operation: str
    max_refs: int = 0
    default_gpu_seconds: float = 30.0
    defaults: dict[str, Any] = {}
    graph: dict[str, Any]
    bindings: Bindings
    version: int = 1
    origin: str = "builtin"  # or "company"
    id: str | None = None  # company templates: the row id

    @property
    def model_id(self) -> str:
        return f"comfyui:{self.name}"

    @property
    def required_refs(self) -> int:
        return sum(1 for t in self.bindings.references if not t.optional)

    def validate_graph(self) -> Template:
        """Every bound node exists and has the bound input; the output node exists."""
        graph = self.graph
        if not graph:
            raise TemplateError("the graph is empty")
        for nid, node in graph.items():
            if not isinstance(node, dict) or "class_type" not in node or not isinstance(node.get("inputs"), dict):
                raise TemplateError(f"node {nid} is not an API-format node (class_type + inputs); "
                                    "export the workflow with 'Save (API)'")
        targets: list[tuple[str, Target]] = [(k, t) for k in SCALARS for t in getattr(self.bindings, k)]
        targets += [("references", t) for t in self.bindings.references]
        targets += [("mask", t) for t in self.bindings.mask]
        targets += [(f"params.{k}", t) for k, ts in self.bindings.params.items() for t in ts]
        for what, t in targets:
            node = graph.get(t.node)
            if node is None:
                raise TemplateError(f"binding {what} names node {t.node}, which is not in the graph")
            if t.input not in node["inputs"]:
                raise TemplateError(f"binding {what}: node {t.node} ({node['class_type']}) has no input {t.input!r}")
        if self.bindings.output.node not in graph:
            raise TemplateError(f"the output node {self.bindings.output.node} is not in the graph")
        if len(self.bindings.references) < self.max_refs:
            raise TemplateError(f"max_refs is {self.max_refs} but only {len(self.bindings.references)} "
                                "reference slots are bound")
        return self


def _set(graph: dict, targets: list[Target], value: Any) -> None:
    for t in targets:
        graph[t.node]["inputs"][t.input] = value


def _frames(t: Target, seconds: float, fps: int) -> int:
    if t.unit != "frames":
        return seconds  # type: ignore[return-value]
    n = max(1, round(seconds * fps / t.multiple)) * t.multiple
    return int(n + t.offset)


def apply(tpl: Template, req: GenRequest, *, seed: int, ref_names: list[str],
          mask_name: str | None = None) -> dict[str, Any]:
    """The graph with the request's prompt, seed, size, length, references and params written in."""
    b = tpl.bindings
    if len(ref_names) < tpl.required_refs:
        raise TemplateError(f"{tpl.label or tpl.name} needs {tpl.required_refs} reference picture(s); "
                            f"got {len(ref_names)}")
    if len(ref_names) > len(b.references):
        raise TemplateError(f"{tpl.label or tpl.name} takes at most {len(b.references)} reference picture(s); "
                            f"got {len(ref_names)}")
    graph = copy.deepcopy(tpl.graph)
    d = tpl.defaults
    _set(graph, b.prompt, req.prompt)
    if b.negative:
        _set(graph, b.negative, req.negative or d.get("negative", ""))
    _set(graph, b.seed, seed)
    width, height = req.width or d.get("width"), req.height or d.get("height")
    if width is not None:
        _set(graph, b.width, int(width))
    if height is not None:
        _set(graph, b.height, int(height))
    fps = int(req.fps or d.get("fps") or 16)
    seconds = float(req.seconds or d.get("seconds") or 5)
    for t in b.length:
        graph[t.node]["inputs"][t.input] = _frames(t, seconds, fps)
    _set(graph, b.fps, fps)
    for i, t in enumerate(b.references):
        if i < len(ref_names):
            graph[t.node]["inputs"][t.input] = ref_names[i]
        elif ref_names:
            graph[t.node]["inputs"][t.input] = ref_names[0]
    if mask_name:
        _set(graph, b.mask, mask_name)
    for key, targets in b.params.items():
        if key in req.params:
            _set(graph, targets, req.params[key])
    return graph


@functools.lru_cache
def builtins() -> dict[str, Template]:
    """The templates shipped in workflows/*.json, validated (a broken one stops start-up in tests)."""
    out: dict[str, Template] = {}
    for path in sorted(WORKFLOWS.glob("*.json")):
        data = json.loads(path.read_text())
        tpl = Template(**data, origin="builtin").validate_graph()
        if tpl.name != path.stem:
            raise TemplateError(f"{path.name}: name {tpl.name!r} must match the file name")
        out[tpl.name] = tpl
    return out


class TemplateIn(BaseModel):
    """A company template as sent to the API."""
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    label: str = ""
    kind: str = Field(pattern=r"^(image|video|audio)$")
    operation: str
    max_refs: int = Field(0, ge=0, le=16)
    default_gpu_seconds: float = Field(30.0, gt=0)
    defaults: dict[str, Any] = {}
    graph: dict[str, Any]
    bindings: Bindings


def from_row(row) -> Template:
    return Template(name=row.name, label=row.label or row.name, kind=row.kind, operation=row.operation,
                    max_refs=row.max_refs, default_gpu_seconds=float(row.default_gpu_seconds),
                    defaults=row.defaults or {}, graph=row.graph, bindings=Bindings(**row.bindings),
                    version=row.version, origin="company", id=str(row.id))
