# SPDX-License-Identifier: AGPL-3.0-or-later
"""The spending rule every writing run passes before it is queued.

A paid run needs a ceiling: no `max_cost_usd` → 422 with the estimate (the client shows it and asks);
an estimate above the ceiling → 409 with the estimate. Included-plan runs need no ceiling.
"""
from __future__ import annotations

import os
from decimal import Decimal

from fastapi import status

from studio.llm.estimate import Estimate, estimate
from studio.projects.errors import ApiError


def writing_model() -> str:
    """The model writing runs use (STUDIO_WRITING_MODEL, default Claude Opus 5.5)."""
    return os.environ.get("STUDIO_WRITING_MODEL", "").strip() or "claude-opus-5-5"


def check(feature: str, model: str, input_chars: int, max_cost_usd: float | Decimal | None) -> Estimate:
    est = estimate(feature, model, input_chars)
    if est.included:
        return est
    if max_cost_usd is None:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "cost_ceiling_required",
                       f"This run is expected to cost about ${est.cost_usd}. Set max_cost_usd to go ahead.",
                       estimate=est.as_dict())
    if est.cost_usd > Decimal(str(max_cost_usd)):
        raise ApiError(status.HTTP_409_CONFLICT, "cost_ceiling_exceeded",
                       f"This run is expected to cost about ${est.cost_usd}, above your limit of "
                       f"${Decimal(str(max_cost_usd))}.", estimate=est.as_dict())
    return est
