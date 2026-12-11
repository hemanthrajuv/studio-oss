# SPDX-License-Identifier: AGPL-3.0-or-later
"""The plugin SDK (open-source-release group 7): one set of contract types, manifest checks before a
plugin loads, the owner's plugin list, and a conformance kit that catches each broken rule."""
from __future__ import annotations

import socket

import pytest
import studio_plugin_sdk as sdk
from studio_plugin_sdk import Account, Estimate, GenRequest, Handle, PluginManifest, ProviderError, Status
from studio_plugin_sdk.testing import Case, check

from studio.generation.providers import contract, registry
from studio.generation.providers.mock import MockProvider

# --- one source of truth ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["GenRequest", "Estimate", "Handle", "Status", "Output", "Account", "ModelSpec",
                                  "Reference", "RunContext", "TestResult", "ProviderError", "Provider",
                                  "supports_cancel", "FINAL_STATES"])
def test_app_contract_is_the_sdk_contract(name):
    assert getattr(contract, name) is getattr(sdk, name)


def test_sdk_names_match_the_guide():
    assert sdk.GenerationRequest is sdk.GenRequest and sdk.Quote is sdk.Estimate and sdk.JobStatus is sdk.Status
    assert sdk.SDK_VERSION.split(".")[0] == "1"


# --- the conformance kit -----------------------------------------------------------------------------------


def _req(**params) -> GenRequest:
    return GenRequest(model_id="mock:image", operation="image.generate", prompt="a lighthouse", seed=3,
                      width=64, height=64, params=params)


def test_mock_provider_passes_the_kit():
    report = check(MockProvider(), [
        Case(name="image", request=_req(mock_steps=2)),
        Case(name="vendor error", request=_req(mock_fail="prompt rejected by policy"), expect="failed",
             error_contains="rejected by policy"),
        Case(name="cancel", request=_req(mock_steps=5), cancel=True),
    ])
    assert report.ok, str(report)


class _Fake:
    """A provider whose misbehaviour is chosen per test."""

    id = "fake"

    def __init__(self, *, price=0.0, network=False, same_id=False, backwards=False, generic_error=False):
        self.price, self.network, self.same_id = price, network, same_id
        self.backwards, self.generic_error = backwards, generic_error
        self.polls: dict[str, int] = {}
        self.n = 0

    def models(self):
        return [sdk.ModelSpec(model_id=f"{self.id}:image", label="Fake", kind="image", operations=["image.generate"])]

    async def estimate(self, req, acct):
        return Estimate(cost_usd=self.price)

    async def generate(self, req, acct, ctx):
        if self.network:
            socket.create_connection(("api.vendor.example", 443), timeout=1)
        self.n += 1
        hid = "same" if self.same_id else f"job-{self.n}"
        self.polls[hid] = 0
        return Handle(id=hid)

    async def status(self, h, acct):
        self.polls[h.id] = self.polls.get(h.id, 0) + 1
        p = self.polls[h.id]
        if self.generic_error:
            return Status(state="failed", error="Error")
        if self.backwards and p == 2:
            return Status(state="queued")
        if p < 3:
            return Status(state="running")
        return Status(state="succeeded", outputs=[sdk.Output(kind="image", content_type="image/png",
                                                             filename="a.png", data=b"png")])

    async def test(self, acct):
        return sdk.TestResult(ok=True, message="ok")


def _fail_case():
    return Case(name="fails", request=_req(), expect="failed", error_contains="quota")


def test_kit_catches_network_access():
    report = check(_Fake(network=True), [Case(request=_req()), _fail_case()])
    assert "no network" in report.failed()
    assert "api.vendor.example" in "\n".join(report.results["no network"].details)


def test_kit_catches_paid_work_without_a_quote():
    report = check(_Fake(price=0.5), [Case(request=_req())])
    assert "quote before paid work" in report.failed()
    assert "without an accepted quote" in "\n".join(report.results["quote before paid work"].details)


def test_kit_catches_reused_job_ids_and_backwards_status():
    report = check(_Fake(same_id=True, backwards=True), [Case(request=_req()), Case(request=_req())])
    assert {"job ids", "status transitions"} <= set(report.failed())


def test_kit_catches_errors_without_the_vendors_words():
    report = check(_Fake(generic_error=True), [_fail_case()])
    assert "real error messages" in report.failed()


def test_kit_passes_a_provider_that_refuses_without_a_quote():
    class Careful(_Fake):
        async def generate(self, req, acct, ctx):
            if ctx.quote_id is None:
                raise ProviderError("no accepted quote; nothing started")
            return await super().generate(req, acct, ctx)

    report = check(Careful(price=0.5), [Case(request=_req())])
    assert report.results["quote before paid work"].ok, str(report)


# --- manifest checks at discovery --------------------------------------------------------------------------


class _EP:
    def __init__(self, name, obj):
        self.name, self.value, self.dist, self._obj = name, f"fake:{name}", None, obj

    def load(self):
        return self._obj


def _plugin(name, manifest):
    class P(_Fake):
        id = name

    if manifest is not None:
        P.manifest = manifest
    return P


def _manifest(**over):
    base = dict(name="good", version="1.0.0", sdk=">=1,<2", licence="Apache-2.0", capabilities=["image"],
                model_licences={"good:image": "vendor terms"})
    return {**base, **over}


@pytest.fixture
def fake_plugins(monkeypatch):
    plugins = [
        _EP("good", _plugin("good", PluginManifest(**_manifest()))),
        _EP("bare", _plugin("bare", None)),
        _EP("nolicence", _plugin("nolicence", _manifest(name="nolicence", licence=""))),
        _EP("future", _plugin("future", _manifest(name="future", sdk=">=2,<3"))),
    ]
    monkeypatch.setattr(registry.md, "entry_points", lambda group: plugins if group == "studio.providers" else [])
    registry.reset()
    yield
    registry.reset()


def test_discovery_checks_each_manifest(fake_plugins):
    e = registry.entries()
    assert e["good"].loaded and e["good"].manifest.licence == "Apache-2.0"
    assert not e["bare"].loaded and "no manifest" in e["bare"].error
    assert not e["nolicence"].loaded and e["nolicence"].error == "the manifest declares no licence"
    assert not e["future"].loaded and "needs SDK >=2,<3" in e["future"].error
    assert e["mock"].loaded and e["mock"].manifest is None  # built-ins need no manifest


def test_owner_sees_installed_plugins_with_licences_and_reasons(fake_plugins, person):
    r = person.client.get("/api/admin/plugins")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sdk_version"] == sdk.SDK_VERSION
    by_id = {p["id"]: p for p in body["plugins"]}
    assert by_id["mock"]["builtin"] and by_id["mock"]["licence"].startswith("AGPL-3.0-or-later")
    good = by_id["good"]
    assert good["loaded"] and good["licence"] == "Apache-2.0" and good["version"] == "1.0.0"
    assert good["model_licences"] == {"good:image": "vendor terms"} and good["capabilities"] == ["image"]
    assert by_id["future"]["loaded"] is False and "needs SDK" in by_id["future"]["reason"]
    assert by_id["bare"]["licence"] is None


def test_plugin_list_is_for_owners_only(fake_plugins, person):
    from invitehelpers import join

    artist = join(person, "artist")
    assert artist.client.get("/api/admin/plugins").status_code == 403


def test_skipped_plugin_still_shows_what_it_declared():
    from studio_plugin_sdk import ManifestProblem
    from studio_plugin_sdk import manifest as m

    class Old:
        manifest = {"name": "old", "version": "1.0", "licence": "Apache-2.0", "sdk": ">=2,<3",
                    "capabilities": ["image"]}

    with pytest.raises(ManifestProblem, match="needs SDK >=2,<3") as e:
        m.check(Old, "1.0.0")
    assert e.value.manifest.licence == "Apache-2.0" and list(e.value.manifest.capabilities) == ["image"]
    with pytest.raises(ManifestProblem) as e:
        m.check(type("NoLicence", (), {"manifest": {"name": "x", "version": "1", "sdk": ">=1"}}), "1.0.0")
    assert e.value.manifest is None


def test_template_plugin_ships_an_mit0_manifest():
    import pathlib
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[3] / "plugins" / "template-provider"
    meta = tomllib.loads((root / "pyproject.toml").read_text())
    assert meta["project"]["license"] == "MIT-0"
    assert meta["project"]["entry-points"]["studio.providers"] == {"template": "studio_provider_template:TemplateProvider"}
    assert 'licence="MIT-0"' in (root / "src" / "studio_provider_template" / "__init__.py").read_text()


def test_kit_fails_a_plugin_that_skips_estimate():
    class NoEstimate(_Fake):
        estimate = None  # never quotes: paid work could start without a price

    report = check(NoEstimate(), [Case(request=_req())])
    assert "quote before paid work" in report.failed()
    assert "estimate() failed" in "\n".join(report.results["quote before paid work"].details)
