# SPDX-License-Identifier: AGPL-3.0-or-later
"""The step kind registry: the actions a workflow step may run.

    StepKind(name="dev.premise.draft", inputs=(Input("idea", ...),), output_type="premise_version",
             paid=False, pool="llm", permission="content.edit", start=..., output=...)

Each kind wraps an action another change already offers. `start(sc)` runs, inside the run's scope and a
transaction acting as the run's starter, the same route function the button calls; it returns the jobs that
route queued. `output(sc, jobs)` names what they made (`{type, id, version}`). `estimate(sc)` (paid kinds)
prices one round in USD. `text(db, ref)` gives the output's text for the judge. Adapters live in
`studio.workflows.adapters` and register themselves at import.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from decimal import Decimal
from typing import Any

OUTPUT_TYPES = ("premise_version", "script_version", "critique", "breakdown_version", "card_versions",
                "references", "keyframes", "final_keyframes")


@dataclasses.dataclass(frozen=True)
class Input:
    name: str
    accepts: tuple[str, ...]
    project_fields: tuple[str, ...] = ()
    required: bool = True
    description: str = ""

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "accepts": list(self.accepts), "required": self.required,
                "project_sources": [f"project.{f}" for f in self.project_fields], "description": self.description}


@dataclasses.dataclass(frozen=True)
class StepKind:
    name: str
    title: str
    description: str
    inputs: tuple[Input, ...]
    output_type: str
    paid: bool
    pool: str
    permission: str
    prompt_kinds: tuple[str, ...] = ()
    model_kind: str | None = None  # text | image
    start: Callable[..., list] | None = None
    output: Callable[..., dict] | None = None
    estimate: Callable[..., Decimal | None] | None = None
    text: Callable[..., str] | None = None
    revisable: bool = True

    def models(self) -> list[str]:
        """The model ids a step of this kind may set (text models priced by the gateway, or the catalogue's
        image models); [] when the kind takes no model setting."""
        if self.model_kind == "text":
            from studio.llm.estimate import PRICES
            return list(PRICES)
        if self.model_kind == "image":
            from studio.generation import catalog
            return sorted({m.model_id for _, m in catalog.all_specs() if m.kind == "image"})
        return []

    def check_model(self, model: str) -> str | None:
        """None when `model` fits this kind, else the problem."""
        if self.model_kind not in ("text", "image"):
            return f"{self.name} takes no model setting"
        allowed = self.models()
        if model in allowed:
            return None
        return f"unknown {self.model_kind} model {model!r} (models: {', '.join(allowed)})"

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputs": [i.public() for i in self.inputs], "output_type": self.output_type, "paid": self.paid,
                "permission": self.permission, "prompt_kinds": list(self.prompt_kinds), "model_kind": self.model_kind,
                "models": self.models()}


KINDS: dict[str, StepKind] = {}


def register(kind: StepKind) -> StepKind:
    if kind.output_type not in OUTPUT_TYPES:
        raise ValueError(f"{kind.name}: unknown output type {kind.output_type!r}")
    KINDS[kind.name] = kind
    return kind


def load() -> dict[str, StepKind]:
    from studio.workflows import adapters  # noqa: F401 - registers the kinds
    return KINDS


def get(name: str) -> StepKind | None:
    return load().get(name)


def catalogue() -> list[dict[str, Any]]:
    return [k.public() for k in load().values()]
