# SPDX-License-Identifier: AGPL-3.0-or-later
"""Estimates and the spending rule (2.3): fake adapter priced and included."""
import json
from decimal import Decimal

import pytest

from studio.llm import estimate as est
from studio.llm.fake import FAKE
from studio.projects.errors import ApiError
from studio.writing import quote


@pytest.fixture
def paid():
    FAKE.paid = True
    yield
    FAKE.paid = False


def test_included_source_costs_nothing():
    e = est.estimate("writing.premise", "claude-opus-5-5", 40_000, source="fake")
    assert e.included and e.cost_usd == 0
    assert quote.check("writing.premise", "claude-opus-5-5", 40_000, None).included


def test_paid_estimate_uses_the_price_table(paid):
    e = est.estimate("writing.premise", "claude-opus-5-5", 40_000, source="fake")
    # 10k tokens in at $4/M + 1,750 tokens out at $20/M = 0.04 + 0.035 -> 0.08 (rounded up to the cent)
    assert not e.included and e.cost_usd == Decimal("0.08")
    assert est.estimate("writing.premise", "claude-haiku-5-5", 40_000, source="fake").cost_usd == Decimal("0.01")
    assert est.estimate("x", "unknown-model", 4_000, source="anthropic").cost_usd == \
        est.estimate("x", "claude-opus-5-5", 4_000, source="anthropic").cost_usd


def test_claude_cli_is_included():
    assert est.estimate("writing.critique", "claude-opus-5-5", 100_000, source="claude_cli").included


def test_missing_ceiling_is_422_with_the_estimate(paid):
    with pytest.raises(ApiError) as e:
        quote.check("writing.premise", "claude-opus-5-5", 40_000, None)
    assert e.value.status_code == 422 and e.value.error == "cost_ceiling_required"
    assert e.value.extra["estimate"] == {"cost_usd": 0.08, "included": False, "model": "claude-opus-5-5",
                                         "input_chars": 40_000}


def test_exceeded_ceiling_is_409(paid):
    with pytest.raises(ApiError) as e:
        quote.check("writing.premise", "claude-opus-5-5", 40_000, 0.05)
    assert e.value.status_code == 409 and e.value.error == "cost_ceiling_exceeded"
    assert quote.check("writing.premise", "claude-opus-5-5", 40_000, 0.08).cost_usd == Decimal("0.08")


def test_replies_file_sets_paid_and_canned_replies(tmp_path, monkeypatch):
    f = tmp_path / "fake.json"
    f.write_text(json.dumps({"_paid": True, "writing.premise": {"text": "From the file"}}))
    monkeypatch.setenv("STUDIO_FAKE_REPLIES", str(f))
    assert not est.estimate("writing.premise", "claude-opus-5-5", 4_000, source="fake").included
    from studio.llm.fake import _file_replies
    assert _file_replies()["writing.premise"]["text"] == "From the file"
    f.write_text("not json")
    assert _file_replies() == {}
