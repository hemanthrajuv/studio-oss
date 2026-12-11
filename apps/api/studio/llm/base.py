# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared shapes for model adapters."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from decimal import Decimal
from typing import Any, Protocol

StreamFn = Callable[[str], None]


class LLMError(RuntimeError):
    """A model call failed; the message says why in plain words. `cost_usd` is what the provider
    charged for the failed call, when it says (recorded in the usage ledger with ok=false)."""

    def __init__(self, message: str = "", cost_usd: Decimal | None = None):
        super().__init__(message)
        self.cost_usd = cost_usd


@dataclasses.dataclass(frozen=True)
class ImageInput:
    """A picture sent with a call (gateway `images=`): read from media storage by the gateway."""
    media_id: str
    media_type: str      # image/png, image/jpeg, ...
    data: bytes = dataclasses.field(repr=False)

    @property
    def suffix(self) -> str:
        return {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
                "image/webp": ".webp"}.get(self.media_type, ".img")


@dataclasses.dataclass(frozen=True)
class Request:
    feature: str
    system: str
    prompt: str
    model: str
    schema: dict | None = None
    effort: str | None = None
    max_tokens: int = 64000
    images: tuple[ImageInput, ...] = ()  # attached in order as Picture 1, Picture 2, ...
    web: str = "none"                    # none | search | search+fetch (from the agent's policy)
    web_domains: tuple[str, ...] = ()    # the only sites the model's web tools may reach (agent-security 4.2)


@dataclasses.dataclass
class Result:
    text: str
    data: Any = None              # parsed structured output when a schema was given
    model: str = ""               # the model that actually answered, when the source says
    cost_usd: Decimal | None = None


class Adapter(Protocol):
    name: str

    def complete(self, req: Request, stream: StreamFn | None) -> Result: ...
