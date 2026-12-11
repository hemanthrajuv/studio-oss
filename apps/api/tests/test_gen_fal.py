# SPDX-License-Identifier: AGPL-3.0-or-later
"""8.2: the fal.ai provider against recorded HTTP fixtures (tests/fixtures/fal, replayed through an
httpx.MockTransport; no call leaves the machine). Models are unavailable without a key; a two-take quote
shows fal's unit price and when it was fetched; the price is reused for at most an hour; a failed price
fetch with no recent price gives no quote; a run submits, polls, downloads and is charged at the price;
fal URLs off fal's hosts are refused; the key never reaches the logs."""
import asyncio
import datetime as dt
import json
import logging
import pathlib
import uuid

import httpx
import pytest
from sqlalchemy import text

from genshothelpers import pass_gate_d, scene_12b
from jobhelpers import clear_queue
from studio.db import owner_engine, tenant_session
from studio.generation import presets
from studio.generation.providers import netguard, registry
from studio.generation.providers.contract import Account, GenRequest, Handle, ProviderError, Reference, RunContext
from studio.generation.providers.fal import FalProvider, Price
from videotakehelpers import gate, keyframe, set_shot, set_video_models

FIX = pathlib.Path(__file__).parent / "fixtures" / "fal"
VIDEO = pathlib.Path(__file__).parents[1] / "studio" / "generation" / "providers" / "fixtures" / "mock_video.mp4"
KEY = "fal-test-4f1d9a2b7c3e"
KLING = "fal:kling-i2v"
PUBLIC = "93.184.216.34"


def fixture(name):
    return json.loads((FIX / name).read_text())


class Recorded:
    """Replays the recorded answers; `price` picks the pricing answer ("ok", "401", "down")."""

    def __init__(self, price="ok", result="result.json", status=("status_queued.json", "status_done.json")):
        self.price, self.result, self.status = price, result, list(status)
        self.calls: list[tuple[str, str, str, dict]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.headers["host"], req.url.path
        self.calls.append((req.method, host, path, dict(req.headers)))
        if req.method == "POST":
            self.submitted = json.loads(req.content)
        if host == "api.fal.ai" and path == "/v1/models/pricing":
            if self.price == "down":
                return httpx.Response(503, json={"error": {"type": "server_error", "message": "upstream timeout"}})
            if self.price == "401":
                return httpx.Response(401, json=fixture("pricing_401.json"))
            return httpx.Response(200, json=fixture("pricing.json"))
        if host == "queue.fal.run" and req.method == "POST":
            return httpx.Response(200, json=fixture("submit.json"))
        if host == "queue.fal.run" and path.endswith("/status"):
            return httpx.Response(200, json=fixture(self.status.pop(0) if len(self.status) > 1 else self.status[0]))
        if host == "queue.fal.run" and path.endswith("/cancel"):
            return httpx.Response(202, json={"status": "CANCELLATION_REQUESTED"})
        if host == "queue.fal.run":
            return httpx.Response(200, json=fixture(self.result))
        if host == "v3.fal.media":
            return httpx.Response(200, content=VIDEO.read_bytes(), headers={"content-type": "video/mp4"})
        return httpx.Response(404)

    def count(self, host, path_part=""):
        return sum(1 for _m, h, p, _ in self.calls if h == host and path_part in p)


@pytest.fixture
def dns(monkeypatch):
    monkeypatch.setattr(netguard, "resolve", lambda host, port: [PUBLIC])


@pytest.fixture
def fal(dns):
    registry.reset()
    rec = Recorded()
    entry = registry.entries()["fal"]
    entry.provider._transport = httpx.MockTransport(rec)
    yield rec
    registry.reset()


def save_key(person):
    r = person.client.put("/api/providers/fal/account", json={"secret": KEY})
    assert r.status_code == 200, r.text


def models(person):
    return {m["model_id"]: m for m in person.client.get("/api/models").json()}


# --- catalogue and key -----------------------------------------------------------------------------

def test_models_unavailable_without_a_key_and_available_with_one(person, fal):
    m = models(person)[KLING]
    assert not m["available"] and "add your key" in m["reason"]
    save_key(person)
    assert models(person)[KLING]["available"]
    r = person.client.post("/api/providers/fal/test")
    assert r.status_code == 200 and r.json()["ok"], r.text
    _m, _h, _p, headers = fal.calls[-1]
    assert headers["authorization"] == f"Key {KEY}"
    fal.price = "401"
    r = person.client.post("/api/providers/fal/test")
    assert not r.json()["ok"] and "Invalid API key provided" in r.json()["message"]


# --- quotes ----------------------------------------------------------------------------------------

@pytest.fixture
def shot(person, fal):
    clear_queue()
    presets.sync()
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    gate(person, sc.project_id, False)
    set_shot(person, sc.shot_id, motion_prompt="Nell raises the lamp", seconds=4)
    keyframe(person, sc.project_id, sc.shot_id)
    save_key(person)  # a model is chosen in Settings → Models only once its provider is configured
    set_video_models(person, draft=KLING, final=KLING)
    return sc


def test_two_takes_quote_shows_unit_price_and_fetched_time_and_reuses_it_for_an_hour(person, shot, fal):
    r = person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={})
    assert r.status_code == 201, r.text
    q = r.json()["quote"]
    item = q["items"][0]
    assert item["model_id"] == KLING and item["count"] == 2
    assert q["total_usd"] == pytest.approx(2 * 4 * 0.07)  # two takes × 4 s × $0.07 per second
    assert "$0.07 per seconds" in item["basis"] and "fetched" in item["basis"]
    assert "fal.ai pricing API" in item["price_source"]
    assert r.json()["started"] is False and q["needs_yes"]  # paid: nothing runs before a yes
    with tenant_session(person.company_id) as db:
        row = db.execute(text("select unit, unit_price, currency, fetched_at from vendor_prices "
                              "where provider_id = 'fal' and model_id = :m"), {"m": KLING}).one()
    assert row.unit == "seconds" and float(row.unit_price) == 0.07 and row.currency == "USD"
    assert row.fetched_at.strftime("%Y-%m-%d %H:%M UTC") in item["basis"]
    assert fal.count("api.fal.ai") == 1
    # within the hour: the held price is reused, fal is not asked again
    assert person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={}).status_code == 201
    assert fal.count("api.fal.ai") == 1
    # older than an hour: fetched again
    with owner_engine().begin() as c:
        c.execute(text("update vendor_prices set fetched_at = now() - interval '61 minutes'"))
    assert person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={}).status_code == 201
    assert fal.count("api.fal.ai") == 2


def test_price_fetch_failure_gives_no_quote(person, shot, fal):
    fal.price = "down"
    r = person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={})
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "estimate_failed"
    assert "could not be fetched" in r.json()["detail"] and "no quote" in r.json()["detail"]
    with tenant_session(person.company_id) as db:
        assert db.scalar(text("select count(*) from quotes")) == 0
        assert db.scalar(text("select count(*) from take_pairs")) == 0
    # a held price over an hour old does not count
    with tenant_session(person.company_id) as db:
        db.execute(text("insert into vendor_prices (company_id, provider_id, model_id, unit, unit_price, fetched_at) "
                        "values (:c, 'fal', :m, 'seconds', 0.07, now() - interval '2 hours')"),
                   {"c": person.company_id, "m": KLING})
    r = person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={})
    assert r.status_code == 409 and r.json()["error"] == "estimate_failed"


# --- runs ------------------------------------------------------------------------------------------

def held_price(company, model_id):
    return Price("seconds", __import__("decimal").Decimal("0.07"), "USD", dt.datetime.now(dt.UTC))


def provider(rec) -> FalProvider:
    return FalProvider(transport=httpx.MockTransport(rec), price_cache=(held_price, lambda *a: None))


def request(**params) -> GenRequest:
    return GenRequest(model_id=KLING, operation="video.i2v", prompt="Nell raises the lamp", seconds=5, params=params,
                      references=[Reference(name="start", role="start_frame", content_type="image/png",
                                            loader=lambda: b"\x89PNG\r\n\x1a\nframe")])


def acct() -> Account:
    return Account(provider_id="fal", company_id=str(uuid.uuid4()), secret=KEY)


def test_a_run_submits_polls_downloads_and_is_charged_at_the_price(dns, caplog):
    rec = Recorded()
    p = provider(rec)
    caplog.set_level(logging.DEBUG)

    async def go():
        h = await p.generate(request(), acct(), RunContext())
        first = await p.status(h, acct())
        done = await p.status(h, acct())
        return h, first, done
    h, first, done = asyncio.run(go())
    submit = next(c for c in rec.calls if c[0] == "POST")
    assert submit[1] == "queue.fal.run" and submit[2] == "/fal-ai/kling-video/v2.1/standard/image-to-video"
    assert h.id == "764cabcf-b745-4b3e-ae38-1200304cf45b" and h.data["cost_usd"] == pytest.approx(0.35)
    assert first.state == "queued" and "queue position 1" in first.message
    assert done.state == "succeeded" and done.charged and done.cost_usd == pytest.approx(0.35)
    assert done.outputs[0].content_type == "video/mp4" and done.outputs[0].data == VIDEO.read_bytes()
    assert done.gpu_seconds == pytest.approx(41.7)
    media_call = next(c for c in rec.calls if c[1] == "v3.fal.media")
    assert "authorization" not in media_call[3]  # the key goes to fal's API and queue only
    assert KEY not in caplog.text


def test_vendor_failure_keeps_its_words_and_offsite_urls_are_refused(dns):
    p = provider(Recorded(status=("status_failed.json",)))

    async def failed():
        h = await p.generate(request(), acct(), RunContext())
        return await p.status(h, acct())
    st = asyncio.run(failed())
    assert st.state == "failed" and st.error == "Image content was flagged by the safety checker" and not st.charged

    p = provider(Recorded(result="result_offsite.json", status=("status_done.json",)))

    async def offsite():
        h = await p.generate(request(), acct(), RunContext())
        return await p.status(h, acct())
    with pytest.raises(ProviderError, match="does not call"):
        asyncio.run(offsite())
    with pytest.raises(ProviderError, match="does not call"):
        asyncio.run(p.status(Handle(id="x", data={"model_id": KLING, "status_url": "https://evil.example/status",
                                                   "response_url": "https://evil.example/r"}), acct()))


def test_only_priced_inputs_reach_fal(dns):
    rec = Recorded()
    p = provider(rec)
    asyncio.run(p.generate(request(num_images=4, duration="10", resolution="1080p", aspect_ratio="9:16"),
                           acct(), RunContext()))
    assert set(rec.submitted) == {"prompt", "duration", "image_url"}
    assert rec.submitted["duration"] == "5" and rec.submitted["image_url"].startswith("data:image/png;base64,")


def test_cancel_calls_the_cancel_url(dns):
    rec = Recorded()
    p = provider(rec)

    async def go():
        h = await p.generate(request(), acct(), RunContext())
        await p.cancel(h, acct())
    asyncio.run(go())
    assert rec.calls[-1][0] == "PUT" and rec.calls[-1][2].endswith("/cancel")
