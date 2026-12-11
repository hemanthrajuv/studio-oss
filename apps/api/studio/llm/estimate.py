# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a model run is expected to cost, before it starts (shown on every model button).

Tokens are estimated as characters / 4 for the input, plus an expected output size per feature.
Sources on an included plan (the logged-in `claude` CLI) cost nothing extra and say so. The fake
source used in tests and demos is included too, unless it is set to be paid (`FAKE.paid = True`, or
`"_paid": true` in the STUDIO_FAKE_REPLIES file), when it is priced like the API.
"""
from __future__ import annotations

import dataclasses
from decimal import ROUND_UP, Decimal

# USD per million tokens (input, output). Anthropic first-party API rates, 2026-11.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-fable-5-2": (Decimal("8"), Decimal("40")),
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}
DEFAULT_PRICE = PRICES["claude-opus-5-5"]  # an unknown model is priced like the default writing model

# Expected output size in characters per feature (a full page of the kind each one writes).
OUTPUT_CHARS: dict[str, int] = {
    "writing.premise": 7_000,
    "writing.loglines": 1_500,
    "writing.script_draft": 24_000,
    "writing.script_revise": 26_000,
    "writing.critique": 16_000,
}
DEFAULT_OUTPUT_CHARS = 8_000
CHARS_PER_TOKEN = 4
INCLUDED_SOURCES = {"claude_cli"}


@dataclasses.dataclass(frozen=True)
class Estimate:
    cost_usd: Decimal
    included: bool
    model: str
    input_chars: int
    output_chars: int

    def as_dict(self) -> dict:
        return {"cost_usd": float(self.cost_usd), "included": self.included, "model": self.model,
                "input_chars": self.input_chars}


def _is_included(source: str) -> bool:
    if source == "fake":
        from studio.llm.fake import FAKE
        return not FAKE.is_paid()
    return source in INCLUDED_SOURCES


def estimate(feature: str, model: str, input_chars: int, source: str | None = None) -> Estimate:
    """The expected cost of one call. `source` defaults to the adapter the gateway would use."""
    if source is None:
        from studio.config import get_settings
        from studio.llm.gateway import adapter_name
        source = adapter_name(get_settings())
    out_chars = OUTPUT_CHARS.get(feature, DEFAULT_OUTPUT_CHARS)
    if _is_included(source):
        return Estimate(Decimal("0"), True, model, input_chars, out_chars)
    p_in, p_out = PRICES.get(model, DEFAULT_PRICE)
    tokens_in = Decimal(input_chars) / CHARS_PER_TOKEN
    tokens_out = Decimal(out_chars) / CHARS_PER_TOKEN
    cost = (tokens_in * p_in + tokens_out * p_out) / Decimal(1_000_000)
    return Estimate(cost.quantize(Decimal("0.01"), rounding=ROUND_UP), False, model, input_chars, out_chars)
