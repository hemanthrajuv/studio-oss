# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 2.1 and 2.3: provider registry (test and broken plugins) and the mock provider."""
import asyncio
import importlib.metadata as md
import sys
import types

import pytest

from studio.generation.providers import registry
from studio.generation.providers.contract import (
    Account, Estimate, GenRequest, Handle, ModelSpec, RunContext, Status, TestResult)
from studio.generation.providers.mock import MockProvider


class AcmeProvider:
    id = "acme"
    label = "Acme Pictures"
    requires_account = True
    # plugins declare a manifest (open-source-release 7.2); one without is skipped
    manifest = {"name": "acme", "version": "1.0.0", "sdk": ">=1,<2", "licence": "MIT", "capabilities": ["image"]}

    def models(self):
        return [ModelSpec(model_id="acme:fast", label="Acme Fast", kind="image", operations=["image.generate"],
                          max_refs=2, price_basis="$0.04 per image")]

    async def estimate(self, req, acct):
        return Estimate(cost_usd=0.04 * req.count, basis="list price")

    async def generate(self, req, acct, ctx):
        return Handle(id="1")

    async def status(self, h, acct):
        return Status(state="succeeded")

    async def test(self, acct):
        return TestResult(ok=bool(acct.secret), message="connected" if acct.secret else "no key")


def _fake_eps(monkeypatch, eps):
    real = md.entry_points

    def entry_points(**kw):
        if kw.get("group") == registry.ENTRY_POINT_GROUP:
            return eps
        return real(**kw)

    monkeypatch.setattr(md, "entry_points", entry_points)


@pytest.fixture
def plugins(monkeypatch):
    mod = types.ModuleType("acme_studio_test")
    mod.AcmeProvider = AcmeProvider
    monkeypatch.setitem(sys.modules, "acme_studio_test", mod)
    _fake_eps(monkeypatch, [
        md.EntryPoint(name="acme", value="acme_studio_test:AcmeProvider", group=registry.ENTRY_POINT_GROUP),
        md.EntryPoint(name="broken", value="no_such_module_xyz:Provider", group=registry.ENTRY_POINT_GROUP),
    ])
    registry.reset()
    yield
    registry.reset()


def test_plugin_and_broken_plugin_are_listed(plugins):
    found = registry.entries()
    assert {"mock", "comfyui", "acme", "broken"} <= found.keys()
    assert found["acme"].loaded and found["acme"].error is None
    broken = found["broken"]
    assert not broken.loaded and "no_such_module_xyz" in broken.error
    assert broken.models() == []  # its models cannot be chosen
    assert registry.find_model("acme:fast")[1].label == "Acme Fast"
    assert registry.find_model("broken:anything") is None


def test_app_starts_with_a_broken_plugin(plugins):
    from fastapi.testclient import TestClient

    from studio.main import create_app
    app = create_app()  # does not raise
    assert TestClient(app).get("/api/openapi.json").status_code == 200


def test_providers_route_lists_broken_as_unavailable(plugins, person):
    r = person.client.get("/api/providers")
    assert r.status_code == 200, r.text
    by_id = {p["id"]: p for p in r.json()}
    assert by_id["broken"]["loaded"] is False and "no_such_module_xyz" in by_id["broken"]["error"]
    assert by_id["broken"]["models"] == []
    assert by_id["acme"]["loaded"] and by_id["acme"]["models"][0]["model_id"] == "acme:fast"


def test_catalogue_rebuilt_from_loaded_providers(plugins, database):
    from sqlalchemy import text

    from studio.generation import catalog
    assert catalog.sync(force=True) >= 4
    with database.connect() as c:
        ids = set(c.execute(text("select model_id from model_catalog")).scalars())
    assert {"acme:fast", "mock:image", "mock:video", "mock:audio"} <= ids


def test_unconfigured_provider_models_not_available(plugins, person):
    import uuid

    from studio.db import tenant_session
    from studio.generation import catalog
    cid = uuid.UUID(person.company_id)
    with tenant_session(cid) as db:
        acme = catalog.find(db, cid, "acme:fast")
        mock = catalog.find(db, cid, "mock:image")
    assert acme.available is False and "not configured" in acme.reason
    assert mock.available is True


def test_mock_is_hidden_in_prod_unless_enabled(monkeypatch):
    from studio.config import get_settings
    monkeypatch.setattr(get_settings(), "env", "prod")
    monkeypatch.delenv("STUDIO_ENABLE_MOCK", raising=False)
    registry.reset()
    try:
        assert "mock" not in registry.entries()
        monkeypatch.setenv("STUDIO_ENABLE_MOCK", "1")
        assert "mock" in registry.entries(reload=True)
    finally:
        registry.reset()


# --- mock provider (2.3) -----------------------------------------------------------------------------

def _run(p, req):
    async def go():
        h = await p.generate(req, Account(provider_id="mock"), RunContext())
        while True:
            s = await p.status(h, Account(provider_id="mock"))
            if s.final:
                return s
    return asyncio.run(go())


def test_mock_same_prompt_and_seed_give_identical_bytes():
    req = GenRequest(model_id="mock:image", operation="image.generate", prompt="a lighthouse at dusk", seed=7,
                     width=256, height=144)
    a, b = _run(MockProvider(), req), _run(MockProvider(), req)
    assert a.state == "succeeded" and a.outputs[0].data[:8] == b"\x89PNG\r\n\x1a\n"
    assert a.outputs[0].data == b.outputs[0].data
    other = _run(MockProvider(), req.model_copy(update={"seed": 8}))
    assert other.outputs[0].data != a.outputs[0].data


def test_mock_video_and_audio_fixtures():
    p = MockProvider()
    v = _run(p, GenRequest(model_id="mock:video", operation="video.i2v", seed=3))
    a = _run(p, GenRequest(model_id="mock:audio", operation="audio.music", seed=3))
    assert v.outputs[0].content_type == "video/mp4" and v.outputs[0].meta["seed"] == 3
    assert a.outputs[0].data[:4] == b"RIFF"


def test_mock_price_option_estimates_as_set():
    p = MockProvider()
    free = asyncio.run(p.estimate(GenRequest(model_id="mock:image", operation="image.generate"), Account(provider_id="mock")))
    paid = asyncio.run(p.estimate(GenRequest(model_id="mock:image", operation="image.generate", count=4,
                                             params={"mock_price_usd": 0.25}), Account(provider_id="mock")))
    assert free.cost_usd == 0
    assert paid.cost_usd == pytest.approx(1.0) and paid.gpu_seconds > 0


def test_mock_failure_and_cancel():
    p = MockProvider()
    s = _run(p, GenRequest(model_id="mock:image", operation="image.generate",
                           params={"mock_fail": "CUDA out of memory", "mock_charged": True, "mock_price_usd": 1}))
    assert s.state == "failed" and s.error == "CUDA out of memory" and s.charged

    async def cancel_midway():
        acct = Account(provider_id="mock")
        h = await p.generate(GenRequest(model_id="mock:image", operation="image.generate",
                                        params={"mock_steps": 5}), acct, RunContext())
        assert (await p.status(h, acct)).state == "running"
        await p.cancel(h, acct)
        return await p.status(h, acct)
    assert asyncio.run(cancel_midway()).state == "cancelled"
