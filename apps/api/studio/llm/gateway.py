# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one way features call a language model.

    result = gateway.complete(feature="script.draft", system=..., prompt=..., model="claude-opus-5-5",
                              schema=None, stream=on_chunk, company_id=..., project_id=..., job_id=...)

Picks the source (fake in tests; anthropic when ANTHROPIC_API_KEY is set; otherwise the claude
CLI), checks structured output against the schema, and writes a `model_calls` row for every call,
successful or not, in its own transaction so a failing caller does not erase the record.
"""
from __future__ import annotations

import dataclasses
import sys
import time
import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import jsonschema

from studio.config import Settings, get_settings
from studio.db import tenant_session
from studio.db.models import ModelCall
from studio.llm.base import Adapter, ImageInput, LLMError, Request, Result, StreamFn
from studio.llm.fake import FAKE
from studio.llm.untrusted import Untrusted
from studio.agent import gate as agent_gate  # noqa: E402  (agent-security: policy, limits, secrets, untrusted)
from studio.agent.gate import SecretInPrompt  # noqa: F401  (re-exported)

_adapters: dict[str, Adapter] = {}


def adapter_name(settings: Settings) -> str:
    """Which source to use: fake in tests (always), else the configured one, else auto."""
    if settings.is_test:
        return "fake"
    if settings.llm_adapter != "auto":
        return settings.llm_adapter
    return "anthropic" if settings.anthropic_api_key else "claude_cli"


def get_adapter(name: str | None = None) -> Adapter:
    settings = get_settings()
    name = name or adapter_name(settings)
    if settings.is_test and name != "fake":
        raise LLMError("tests never call a real model")
    if name == "fake":
        return FAKE
    if name not in _adapters:
        if name == "anthropic":
            from studio.llm.anthropic_api import AnthropicAdapter
            _adapters[name] = AnthropicAdapter(api_key=settings.anthropic_api_key)
        elif name == "claude_cli":
            from studio.llm.claude_cli import ClaudeCLIAdapter
            _adapters[name] = ClaudeCLIAdapter()
        else:
            raise LLMError(f"unknown model source {name!r}")
    return _adapters[name]


def complete(*, feature: str, system: str, prompt: str | Sequence[str | Untrusted], model: str,
             company_id: uuid.UUID | str,
             schema: dict | None = None, stream: StreamFn | None = None,
             project_id: uuid.UUID | str | None = None, job_id: uuid.UUID | str | None = None,
             user_id: uuid.UUID | str | None = None, effort: str | None = None,
             max_tokens: int = 64000, images: Sequence[uuid.UUID | str] = (),
             prompt_version_id: uuid.UUID | str | None = None, agent: str | None = None,
             web: bool = False, allowed_domains: Sequence[str] = ()) -> Result:
    """Call a model and record the call (a `model_calls` row and a usage entry naming `user_id`, the
    person who caused it: a job's starter, or the request's principal for inline calls).
    `images` are media ids (pictures in the company's storage) sent with the prompt in order, as
    Picture 1, Picture 2, ... `prompt_version_id` is the library or company prompt version the prompt was
    made from (`prompts.resolve`), recorded on the call. Raises LLMError (after recording) when the call fails.
    `agent` names the agent policy (studio.agent.policy; mapped from `feature` when absent): an unknown or
    paused agent is refused before any model is reached. `prompt` may mix strings and `Untrusted` parts,
    rendered as labelled blocks; a prompt holding a secret raises SecretInPrompt (agent-security).
    `web=True` asks for the model's own web tools, limited to `allowed_domains`; only agents whose policy
    has `model_web_tools` get them (agent-security 4.2), every other agent runs without."""
    if schema is not None:
        jsonschema.Draft202012Validator.check_schema(schema)
    guarded = agent_gate.prepare(feature=feature, agent=agent, system=system, prompt=prompt, schema=schema,
                                 company_id=company_id, project_id=project_id, job_id=job_id, user_id=user_id)
    system, prompt, schema = guarded.system, guarded.prompt, guarded.schema
    req = Request(feature=feature, system=system, prompt=prompt, model=model, schema=schema,
                  effort=effort, max_tokens=max_tokens, images=load_images(company_id, images, project_id=project_id, user_id=user_id))
    mode, sites = agent_gate.web_tools(guarded.agent, web, allowed_domains)
    if mode != "none":
        req = dataclasses.replace(req, web=mode, web_domains=sites)
    adapter = get_adapter()
    started = time.monotonic()
    result: Result | None = None
    error: str | None = None
    charged: Decimal | None = None
    try:
        agent_gate.refuse_secrets(guarded, feature=feature, company_id=company_id, project_id=project_id,
                                  job_id=job_id, user_id=user_id)
        result = adapter.complete(req, stream)
        if schema is not None:
            try:
                jsonschema.validate(result.data, schema)
            except jsonschema.ValidationError as e:
                raise LLMError(f"the model's output does not match the schema: {e.message}") from e
        return result
    except LLMError as e:
        error = str(e)
        charged = e.cost_usd
        raise
    except Exception as e:  # a stream callback stopping the call (e.g. job cancelled) is recorded too
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        if error is not None and result is not None and charged is None:
            charged = result.cost_usd  # answered (and was paid for) but the answer was unusable
        _record(company_id=company_id, project_id=project_id, job_id=job_id, user_id=user_id, req=req,
                prompt_version_id=prompt_version_id,
                source=adapter.name, result=result if error is None else None, error=error, charged=charged,
                duration_ms=int((time.monotonic() - started) * 1000))
        _trace(req, result if error is None else None, error, charged, started, prompt_version_id, agent)
        if not isinstance(sys.exc_info()[1], agent_gate.SecretInPrompt):  # refused: audited already
            agent_gate.after(guarded, result if error is None else None, feature=feature, model=req.model,
                             company_id=company_id, project_id=project_id, job_id=job_id, user_id=user_id,
                             duration_ms=int((time.monotonic() - started) * 1000), error=error)


def load_images(company_id: uuid.UUID | str, media_ids: Sequence[uuid.UUID | str], *,
                project_id: uuid.UUID | str | None = None,
                user_id: uuid.UUID | str | None = None) -> tuple[ImageInput, ...]:
    """Read pictures from media storage. Only images of this company are accepted; a call made for a
    project accepts only that project's images, and a call made for a person only when that person can
    view the project (review-and-approval 7.1: no attaching another project's pictures to a judge call)."""
    if not media_ids:
        return ()
    from studio.db.models import Asset, Project
    from studio.media.store import get_store

    out = []
    with tenant_session(company_id) as db:
        if project_id is not None and user_id is not None:
            from studio.projects.tasks import can_view_project
            project = db.get(Project, uuid.UUID(str(project_id)))
            if project is None or not can_view_project(db, project, uuid.UUID(str(user_id))):
                raise LLMError("pictures can only be sent from a project you can view")
        for mid in media_ids:
            try:
                asset = db.get(Asset, uuid.UUID(str(mid)))
            except ValueError:
                asset = None
            if asset is None or not asset.content_type.startswith("image/"):
                raise LLMError(f"picture {mid} is not an image in this company's storage")
            if project_id is not None and str(asset.project_id) != str(project_id):
                raise LLMError(f"picture {mid} is not in this project")
            out.append(ImageInput(media_id=str(asset.id), media_type=asset.content_type,
                                  data=get_store().get(asset.key)))
    return tuple(out)


def _trace(req: Request, result: Result | None, error: str | None, charged: Decimal | None, started: float,
           prompt_version_id, agent: str | None) -> None:
    """An `llm` span on the job's run trace, when there is one (learning-loop 3.1)."""
    import datetime as dt

    from studio.learning import tracer
    ms = int((time.monotonic() - started) * 1000)
    tracer.record("llm", req.feature, started=dt.datetime.now(dt.UTC) - dt.timedelta(milliseconds=ms),
                  duration_ms=ms, input=req.prompt, output=result.text if result else None, error=error,
                  model=(result.model if result and result.model else req.model),
                  cost_usd=result.cost_usd if result else charged,
                  prompt_version_id=uuid.UUID(str(prompt_version_id)) if prompt_version_id else None,
                  refs={"feature": req.feature, "agent": agent})


def _record(*, company_id, project_id, job_id, user_id, req: Request, source: str, result: Result | None,
            error: str | None, charged: Decimal | None, duration_ms: int, prompt_version_id=None) -> None:
    from studio import usage

    cost = result.cost_usd if result else charged
    model = result.model if result and result.model else req.model
    with tenant_session(company_id) as db:
        call = ModelCall(
            company_id=company_id, project_id=project_id, job_id=job_id, feature=req.feature,
            model=model, source=source,
            input_chars=len(req.system) + len(req.prompt), output_chars=len(result.text) if result else 0,
            cost_usd=cost, duration_ms=duration_ms, ok=error is None, error=error[:2000] if error else None,
            prompt_version_id=prompt_version_id)
        db.add(call)
        db.flush()
        usage.record(db, company_id=company_id, project_id=project_id, user_id=user_id, source="llm",
                     provider=source, model=model, cost_usd=cost, ok=error is None,
                     ref_kind="model_call", ref_id=call.id,
                     stage_kind=req.feature.split(".")[0])  # "script.write" → script; else no stage


def as_dict(result: Result) -> dict[str, Any]:
    return {"text": result.text, "data": result.data, "model": result.model,
            "cost_usd": float(result.cost_usd) if result.cost_usd is not None else None}
