# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drafting a template with the copilot: the `workflow.draft_template` job (llm pool).

The model gets the step kind catalogue, the starting definition and the admin's description, and answers
in the definition's JSON schema. The answer is validated exactly as a hand-made definition; if it fails,
the model is asked once more with the problems. The job's result is a proposal (`definition`, `diff`
against the start, `valid`, `problems`): no row is written, the admin saves it through the normal version
or create endpoint. The copilot drafts through the same endpoint (POST /workflow-templates/draft).
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.workflows import definition, registry, templates

JOB = "workflow.draft_template"
MAX_ATTEMPTS = 2  # the draft, and one retry with the validation problems

SYSTEM = ("You design film-production workflows for Studio. A workflow is a JSON definition (schema "
          "studio.workflow/1): an ordered list of steps, each using one registered step kind, with its inputs "
          "connected to project fields or earlier steps' outputs, and a gate (none, human, or judge with a rubric "
          "and a pass score). Use only the step kinds listed, keep step keys short lowercase identifiers, and "
          "answer with the whole definition.")


def output_schema() -> dict[str, Any]:
    """The definition's JSON schema, inlined (no $refs), for structured output."""
    schema = definition.Definition.model_json_schema(by_alias=True)
    defs = schema.pop("$defs", {})

    def inline(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(defs[node["$ref"].split("/")[-1]])
            return {k: inline(v) for k, v in node.items()}
        if isinstance(node, list):
            return [inline(x) for x in node]
        return node
    return inline(schema)


def prompt(description: str, start: dict[str, Any] | None, problems: list[dict] | None = None) -> str:
    rubrics = ", ".join(_rubric_keys())
    parts = [f"Step kinds:\n{json.dumps(registry.catalogue(), indent=1)}",
             f"Rubrics for judge gates: {rubrics}.",
             "Start from this definition:\n" + json.dumps(start, indent=1) if start else "Start from an empty workflow.",
             f"What the admin wants:\n{description.strip()}"]
    if problems:
        parts.append("Your previous answer was refused. Fix these problems and answer with the whole definition:\n"
                     + "\n".join(f"- {p.get('step') or 'definition'} ({p.get('field')}): {p.get('problem')}"
                                 for p in problems))
    return "\n\n".join(parts)


def _rubric_keys() -> list[str]:
    from studio import library
    return sorted(library.current().rubrics)


def diff(start: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """Steps added, removed and changed (field by field) going from `start` to `new`."""
    before = {s["key"]: s for s in (start or {}).get("steps", [])}
    after = {s["key"]: s for s in new.get("steps", [])}
    changed = []
    for key in after.keys() & before.keys():
        fields = sorted(f for f in set(before[key]) | set(after[key]) if before[key].get(f) != after[key].get(f))
        if fields:
            changed.append({"key": key, "fields": {f: {"from": before[key].get(f), "to": after[key].get(f)}
                                                   for f in fields}})
    return {"added": [k for k in after if k not in before], "removed": [k for k in before if k not in after],
            "changed": sorted(changed, key=lambda c: list(after).index(c["key"])),
            "order_changed": [k for k in after if k in before] != [k for k in before if k in after]}


@handler(JOB, pool="llm", max_attempts=1)
def draft_template(ctx: JobContext) -> dict[str, Any]:
    description = ctx.input["description"]
    start = ctx.input.get("start")
    model = ctx.input.get("model")
    problems: list[dict] | None = None
    answer: Any = None
    attempts = 0
    for attempts in range(1, MAX_ATTEMPTS + 1):
        ctx.progress("Drafting the workflow" if attempts == 1 else "Fixing the draft")
        result = ctx.llm(JOB, SYSTEM, prompt(description, start, problems), model, schema=output_schema(),
                         agent=JOB)
        ctx.check()
        answer = result.data
        try:
            with tenant_session(ctx.company_id) as db:
                d = definition.validate(answer, db=db).dump()
            return {"valid": True, "definition": d, "diff": diff(start, d), "problems": [], "attempts": attempts,
                    "start": ctx.input.get("start_ref")}
        except definition.DefinitionError as e:
            problems = e.problems
    return {"valid": False, "definition": answer, "diff": diff(start, answer) if isinstance(answer, dict) else None,
            "problems": problems or [], "attempts": attempts, "start": ctx.input.get("start_ref")}


def enqueue(db, auth, description: str, start_from: dict | None):
    from studio.jobs import queue
    from studio.writing.quote import writing_model
    start, ref = None, None
    if start_from:
        src = templates.pinned(db, start_from["template_id"], start_from.get("version"))
        start = src["definition"]
        ref = {"template_id": src["template_ref"], "version": src["version"]}
    return queue.enqueue(db, auth.company_id, JOB, {"description": description, "start": start, "start_ref": ref,
                                                    "model": writing_model(), "request_id": str(uuid.uuid4())},
                         created_by=auth.user.id)
