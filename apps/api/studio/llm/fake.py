# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fake model source: deterministic canned replies keyed by feature. Forced in tests.

    FAKE.reply("script.draft", text="INT. HOUSE - NIGHT")     # canned text
    FAKE.reply("breakdown", data={"shots": []})               # canned structured output
    FAKE.reply("flaky.feature", error="model overloaded")     # make the call fail
    FAKE.reset()
Without a canned reply: text is "[fake <feature>] <first words of the prompt>", and structured output
is the smallest instance of the schema, except for the features in DEFAULTS (e.g. review.judge, whose
smallest instance scores no criterion and so fails every check the e2e flows start).
"""
from __future__ import annotations

import json
import threading
from typing import Any

from studio.llm.base import LLMError, Request, Result, StreamFn


def minimal_instance(schema: dict) -> Any:
    """The smallest value that satisfies a (simple) JSON schema."""
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        if schema.get(key):
            return minimal_instance(schema[key][0])
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: minimal_instance(props.get(k, {})) for k in schema.get("required", [])}
    if t == "array":
        n = schema.get("minItems", 0)
        return [minimal_instance(schema.get("items", {})) for _ in range(n)]
    if t == "string":
        return "fake" + "x" * max(0, schema.get("minLength", 0) - 4)
    if t == "integer":
        return int(schema.get("minimum", 0))
    if t == "number":
        return schema.get("minimum", 0)
    if t == "boolean":
        return False
    return None


def _judge_passes(schema: dict) -> dict:
    """A passing review.judge answer: every criterion the request's rubric asks for, scored 1."""
    keys = schema["properties"]["criteria"]["items"]["properties"]["key"]["enum"]
    return {"criteria": [{"key": k, "score": 1.0, "note": "Fake judge: holds.", "failed_tiles": []} for k in keys],
            "notes": "Fake judge: every criterion holds."}


# Structured replies for features whose smallest schema instance is not a usable answer.
_BLOCKING_SCRIPT = """import bpy
import math

for ob in list(bpy.data.objects):
    bpy.data.objects.remove(ob)
bpy.ops.mesh.primitive_plane_add(size=20)
bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=1.75, location=(0, 0, 0.875))
bpy.context.active_object.name = "Stand-in"
bpy.ops.object.camera_add(location=(0, -4, 1.6), rotation=(math.radians(90), 0, 0))
cam = bpy.context.active_object
cam.name = "Camera"
cam.data.lens = 35
scene = bpy.context.scene
scene.camera = cam
scene.render.filepath = "/out/still.png"
bpy.ops.render.render(write_still=True)
"""


def _blocking_script(schema: dict) -> dict:
    """A blocking.script answer the allowlist accepts: one stand-in, a ground plane and a camera (the
    minimal instance, script "fake", reads an unbound name and is rightly refused)."""
    return {"script": _BLOCKING_SCRIPT, "notes": "Fake blocking: one stand-in at centre, camera at eye height."}


DEFAULTS = {"review.judge": _judge_passes, "evals.score": _judge_passes,  # evals.score: the same rubric schema
            "blocking.script": _blocking_script}


def _file_replies() -> dict:
    """Canned replies from the JSON file named by STUDIO_FAKE_REPLIES, read on every call, so a test
    driving a separate worker process (e2e) can set and change them: {"<feature>": {"text": ...,
    "data": ..., "cost_usd": ...}, "_paid": true}. In-process FAKE.reply() wins over the file.
    A feature may also list `"when": [{"prompt_contains": "...", "text"|"data"|"error"|"cost_usd": ...}]`: the first
    entry whose phrase is in the request's system or prompt text answers; otherwise the feature's own reply does."""
    import os
    path = os.environ.get("STUDIO_FAKE_REPLIES")
    if not path:
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _prompt_text(req: Request) -> str:
    parts = req.prompt if isinstance(req.prompt, list) else [req.prompt]
    return "\n".join([req.system or ""] + [p if isinstance(p, str) else getattr(p, "text", str(p)) for p in parts])


def _pick(canned: dict, req: Request) -> dict:
    """The first `when` entry whose `prompt_contains` is in the request, else the reply itself."""
    whens = canned.get("when") or []
    if whens:
        said = _prompt_text(req)
        for w in whens:
            if isinstance(w, dict) and w.get("prompt_contains") and w["prompt_contains"] in said:
                return w
    return canned


class FakeAdapter:
    name = "fake"

    def __init__(self) -> None:
        self._replies: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.calls: list[Request] = []
        self.paid = False  # estimates price the fake source like the API (see studio.llm.estimate)
        self.replay = None  # evals-and-arena: a replayer (studio.evals.replay) answers from recordings instead

    def is_paid(self) -> bool:
        return self.paid or bool(_file_replies().get("_paid"))

    def reply(self, feature: str, *, text: str | None = None, data: Any = None,
              error: str | None = None, cost_usd: float | None = None) -> None:
        with self._lock:
            self._replies[feature] = {"text": text, "data": data, "error": error, "cost_usd": cost_usd}

    def reset(self) -> None:
        with self._lock:
            self._replies.clear()
            self.calls.clear()

    def complete(self, req: Request, stream: StreamFn | None) -> Result:
        if self.replay is not None:
            return self.replay(req, stream)
        with self._lock:
            canned = dict(_pick(self._replies.get(req.feature) or _file_replies().get(req.feature) or {}, req))
            self.calls.append(req)
        if canned.get("error"):
            from decimal import Decimal
            charged = canned.get("cost_usd")
            raise LLMError(canned["error"], cost_usd=Decimal(str(charged)) if charged is not None else None)
        if req.schema is not None:
            if canned.get("data") is not None:
                data = canned["data"]
            elif req.feature in DEFAULTS:
                data = DEFAULTS[req.feature](req.schema)
            else:
                data = minimal_instance(req.schema)
            text = json.dumps(data)
        else:
            data = None
            text = canned.get("text") or f"[fake {req.feature}] " + " ".join(req.prompt.split()[:12])
        if stream:
            words = text.split(" ")
            for i, word in enumerate(words):
                stream(word + (" " if i < len(words) - 1 else ""))
        from decimal import Decimal
        cost = canned.get("cost_usd")
        return Result(text=text, data=data, model=req.model,
                      cost_usd=Decimal(str(cost)) if cost is not None else None)


FAKE = FakeAdapter()
