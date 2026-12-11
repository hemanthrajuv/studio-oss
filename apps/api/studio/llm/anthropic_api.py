# SPDX-License-Identifier: AGPL-3.0-or-later
"""The API-key model source: the Anthropic Messages API through the official SDK.

Used when ANTHROPIC_API_KEY is set. Streams text deltas; structured output uses
output_config.format (json_schema). Cost is computed from token usage for models in PRICES,
otherwise left unknown.
"""
from __future__ import annotations

import json
from decimal import Decimal

from studio.llm.base import LLMError, Request, Result, StreamFn

# USD per million tokens (input, output), first-party rates as of 2026-11.
PRICES: dict[str, tuple[str, str]] = {
    "claude-fable-5-2": ("8", "40"),
    "claude-opus-5-5": ("4", "20"),
    "claude-opus-5": ("5", "25"),
    "claude-sonnet-5-5": ("2", "10"),
    "claude-sonnet-5": ("2", "10"),
    "claude-haiku-5-5": ("0.10", "0.50"),
}


def cost_of(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    p = PRICES.get(model)
    if p is None:
        return None
    return (Decimal(p[0]) * input_tokens + Decimal(p[1]) * output_tokens) / Decimal(1_000_000)


def content(req: Request):
    """The user turn: the prompt alone, or each picture (labelled Picture n) and then the prompt."""
    if not req.images:
        return req.prompt
    import base64
    blocks: list[dict] = []
    for i, img in enumerate(req.images, 1):
        blocks.append({"type": "text", "text": f"Picture {i}"})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": img.media_type,
                                                   "data": base64.b64encode(img.data).decode()}})
    blocks.append({"type": "text", "text": req.prompt})
    return blocks


def build_params(req: Request) -> dict:
    params: dict = {
        "model": req.model,
        "max_tokens": req.max_tokens,
        "system": req.system,
        "messages": [{"role": "user", "content": content(req)}],
    }
    output_config: dict = {}
    if req.effort:
        output_config["effort"] = req.effort
    if req.schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": req.schema}
    if output_config:
        params["output_config"] = output_config
    if req.web != "none" and req.web_domains:  # agent-security 4.2: server web tools limited to listed sites
        domains = list(req.web_domains)
        params["tools"] = [{"type": WEB_SEARCH, "name": "web_search", "allowed_domains": domains}]
        if "fetch" in req.web:
            params["tools"].append({"type": WEB_FETCH, "name": "web_fetch", "allowed_domains": domains})
    return params


WEB_SEARCH = "web_search_20260318"  # Claude 4.6 and later; the basic variants are web_search_20250305 /
WEB_FETCH = "web_fetch_20260318"    # web_fetch_20250910 for older models


class AnthropicAdapter:
    name = "anthropic"

    def __init__(self, api_key: str | None = None, client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
        self.client = client

    def complete(self, req: Request, stream: StreamFn | None) -> Result:
        import anthropic
        try:
            with self.client.messages.stream(**build_params(req)) as s:
                for chunk in s.text_stream:
                    if stream and chunk:
                        stream(chunk)
                message = s.get_final_message()
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"could not reach the Anthropic API: {e}") from e
        return result_from_message(message, req)


def result_from_message(message, req: Request) -> Result:
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        raise LLMError(f"the model declined the request ({category or 'refusal'})")
    text = "".join(b.text for b in message.content if getattr(b, "type", None) == "text")
    if message.stop_reason == "max_tokens":
        raise LLMError("the reply was cut off at the token limit")
    usage = message.usage
    cost = cost_of(message.model or req.model, usage.input_tokens, usage.output_tokens)
    if req.schema is not None:
        try:
            data = json.loads(text)
        except ValueError as e:
            raise LLMError(f"the model returned invalid JSON: {e}") from e
        return Result(text=text, data=data, model=message.model or req.model, cost_usd=cost)
    return Result(text=text, model=message.model or req.model, cost_usd=cost)
