# SPDX-License-Identifier: MIT-0
"""The Studio provider contract, run offline against recorded vendor answers (tests/cassettes/*.json).

Record a cassette by calling the vendor once by hand and writing down each request and its answer; mark
the request that starts paid work with "paid": true. Never commit a real API key or customer data."""
from __future__ import annotations

import pathlib

from studio_plugin_sdk import Account, GenRequest
from studio_plugin_sdk.testing import Case, ContractTests

from studio_provider_template import TemplateProvider

CASSETTES = pathlib.Path(__file__).parent / "cassettes"
ACCOUNT = Account(provider_id="template", secret="test-key-not-real")


def _req(prompt: str) -> GenRequest:
    return GenRequest(model_id="template:image", operation="image.generate", prompt=prompt, seed=7, count=1)


class TestTemplateContract(ContractTests):
    provider = TemplateProvider
    cases = [
        Case(name="makes an image", request=_req("a lighthouse at dusk"), cassette=CASSETTES / "ok.json",
             account=ACCOUNT),
        Case(name="vendor refuses", request=_req("a refused prompt"), cassette=CASSETTES / "error.json",
             account=ACCOUNT, expect="failed", error_contains="content policy"),
        Case(name="cancelled", request=_req("a long render"), cassette=CASSETTES / "cancel.json", account=ACCOUNT,
             cancel=True),
    ]


def test_manifest_names_its_licence_and_sdk_range():
    m = TemplateProvider.manifest
    assert m.licence == "MIT-0" and m.sdk == ">=1,<2"


def test_outputs_only_come_from_the_vendors_https_hosts():
    import pytest
    from studio_plugin_sdk import ProviderError

    ok = "https://cdn.vendor.example/job-1/0.png"
    assert TemplateProvider._output_url(ok) == ok
    for bad in ("http://cdn.vendor.example/a.png", "https://169.254.169.254/latest/meta-data",
                "https://vendor.example.attacker.test/a.png", "https://localhost/a.png"):
        with pytest.raises(ProviderError):
            TemplateProvider._output_url(bad)


def test_no_workspace_setting_changes_where_the_plugin_connects():
    assert [s.key for s in TemplateProvider.manifest.settings] == ["api_key"]
