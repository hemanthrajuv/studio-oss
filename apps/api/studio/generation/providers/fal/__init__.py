# SPDX-License-Identifier: AGPL-3.0-or-later
"""The hosted vendor provider: fal.ai with the workspace's own key (takes-and-edits 8.2).

Models come from the curated `fal_models.yaml` (`fal:<name>`). Nothing is available until a workspace
saves its fal.ai key (Settings → Providers); runs then bill that fal.ai account directly, and Studio
never pays for or resells a run.

Estimate: fal.ai's published unit price for the model's endpoint (`GET /v1/models/pricing`), kept in
`vendor_prices` for at most an hour, times the units the request makes (images, megapixels, seconds or
videos). The quote's basis names the unit price and when it was fetched. When no price from the last hour
is held and the price call fails, the estimate fails, so no quote is made and no paid run can start.

Runs: `generate()` submits to fal's queue (`queue.fal.run/<endpoint>`), `status()` polls the status URL
fal returned and, when completed, reads the result and downloads its files, `cancel()` calls the cancel
URL. See `docs/providers.md` ("Hosted vendor: fal.ai") and `client.py` for the egress rules.
"""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import datetime as dt
import pathlib
import time
from decimal import Decimal
from typing import Any

import yaml

from studio.generation.providers.contract import (Account, Estimate, GenRequest, Handle, ModelSpec, Output,
                                                  ProviderError, RunContext, Status, TestResult)
from studio.generation.providers.fal.client import PRICE_URL, QUEUE_BASE, FalHTTP, check_url, vendor_error

MODELS_FILE = pathlib.Path(__file__).with_name("fal_models.yaml")
PRICE_TTL = dt.timedelta(hours=1)
UNIT_WORDS = {"image": "images", "images": "images", "megapixel": "megapixels", "megapixels": "megapixels",
              "second": "seconds", "seconds": "seconds", "video": "videos", "videos": "videos"}
DEFAULT_SIZE = (1024, 1024)
DEFAULT_SECONDS = 5.0
STATES = {"IN_QUEUE": "queued", "IN_PROGRESS": "running"}


@dataclasses.dataclass(frozen=True)
class FalModel:
    name: str
    label: str
    endpoint: str
    kind: str
    operations: list[str]
    max_refs: int
    supports_seed: bool
    unit: str
    inputs: dict[str, str]
    output: str

    @property
    def model_id(self) -> str:
        return f"fal:{self.name}"


@dataclasses.dataclass(frozen=True)
class Price:
    unit: str
    unit_price: Decimal
    currency: str
    fetched_at: dt.datetime


def load_models(path: pathlib.Path = MODELS_FILE) -> dict[str, FalModel]:
    out = {}
    for d in yaml.safe_load(path.read_text()) or []:
        m = FalModel(name=d["name"], label=d["label"], endpoint=d["endpoint"], kind=d["kind"],
                     operations=list(d["operations"]), max_refs=int(d.get("max_refs", 0)),
                     supports_seed=bool(d.get("supports_seed", False)), unit=d["unit"],
                     inputs=dict(d.get("inputs") or {}), output=d["output"])
        out[m.model_id] = m
    return out


# --- the price cache (vendor_prices, per company) ----------------------------------------------------

def _cached(company_id: str, model_id: str) -> Price | None:
    from sqlalchemy import text

    from studio.db import tenant_session
    with tenant_session(company_id) as db:
        row = db.execute(text("select unit, unit_price, currency, fetched_at from vendor_prices "
                              "where provider_id = 'fal' and model_id = :m"), {"m": model_id}).first()
    return Price(row.unit, Decimal(row.unit_price), row.currency, row.fetched_at) if row else None


def _store(company_id: str, model_id: str, p: Price) -> None:
    from sqlalchemy import text

    from studio.db import tenant_session
    with tenant_session(company_id) as db:
        db.execute(text("insert into vendor_prices (company_id, provider_id, model_id, unit, unit_price, currency, "
                        "fetched_at) values (:c, 'fal', :m, :u, :p, :cur, :t) on conflict (company_id, provider_id, "
                        "model_id) do update set unit = excluded.unit, unit_price = excluded.unit_price, "
                        "currency = excluded.currency, fetched_at = excluded.fetched_at"),
                   {"c": company_id, "m": model_id, "u": p.unit, "p": p.unit_price, "cur": p.currency,
                    "t": p.fetched_at})


class FalProvider:
    id = "fal"
    label = "fal.ai"
    requires_account = True
    account_hint = "add your key: save your fal.ai key in Settings → Providers (runs bill your fal.ai account)"

    def __init__(self, *, transport=None, models_file: pathlib.Path = MODELS_FILE, clock=None,
                 price_cache: tuple | None = None):
        self._models = load_models(models_file)
        self._transport = transport  # tests replay recorded HTTP through an httpx.MockTransport
        self._now = clock or (lambda: dt.datetime.now(dt.UTC))
        self._cached, self._store = price_cache or (_cached, _store)

    def models(self) -> list[ModelSpec]:
        return [ModelSpec(model_id=m.model_id, label=m.label, kind=m.kind, operations=m.operations,
                          max_refs=m.max_refs, supports_seed=m.supports_seed, supports_cancel=True,
                          price_basis=f"fal.ai list price per {UNIT_WORDS.get(m.unit, m.unit)}, fetched at quote time",
                          notes=f"fal.ai endpoint {m.endpoint}; billed to your own fal.ai account")
                for m in self._models.values()]

    def _model(self, model_id: str) -> FalModel:
        m = self._models.get(model_id)
        if m is None:
            raise ProviderError(f"fal.ai offers no model {model_id} here.")
        return m

    def _http(self, acct: Account) -> FalHTTP:
        return FalHTTP(acct.secret, transport=self._transport)

    # --- price -------------------------------------------------------------------------------------
    async def price(self, m: FalModel, acct: Account) -> Price:
        """The model's unit price, from this company's cache when under an hour old, else from fal.ai."""
        company = acct.company_id
        held = await asyncio.to_thread(self._cached, company, m.model_id) if company else None
        if held is not None and self._now() - held.fetched_at < PRICE_TTL:
            return held
        if not acct.secret:
            raise ProviderError("No fal.ai key is saved: add your key in Settings → Providers.")
        try:
            code, body = await self._http(acct).json("GET", PRICE_URL, "api", "the price request",
                                                     params={"endpoint_id": m.endpoint})
        except ProviderError as e:
            raise ProviderError(f"The fal.ai price for {m.label} could not be fetched ({e}); no quote is given "
                                "without a current price.") from None
        row = None
        if code == 200 and isinstance(body, dict):
            row = next((p for p in body.get("prices") or [] if p.get("endpoint_id") == m.endpoint), None)
        if row is None:
            why = "fal.ai listed no price for it" if code == 200 else f"fal.ai answered HTTP {code}"
            raise ProviderError(f"The fal.ai price for {m.label} could not be fetched ({why}); no quote is given "
                                "without a current price.")
        try:
            p = Price(unit=str(row["unit"]), unit_price=Decimal(str(row["unit_price"])),
                      currency=str(row.get("currency") or "USD").upper(), fetched_at=self._now())
        except (KeyError, ArithmeticError, ValueError):
            raise ProviderError(f"fal.ai's price for {m.label} could not be read; no quote is given.") from None
        if p.unit_price < 0:
            raise ProviderError(f"fal.ai's price for {m.label} could not be read; no quote is given.")
        if company:
            await asyncio.to_thread(self._store, company, m.model_id, p)
        return p

    @staticmethod
    def units(m: FalModel, unit: str, req: GenRequest) -> float:
        word = UNIT_WORDS.get(unit.lower())
        n = max(1, req.count)
        if word in ("images", "videos"):
            return float(n)
        if word == "megapixels":
            w, h = req.width or DEFAULT_SIZE[0], req.height or DEFAULT_SIZE[1]
            return round(w * h / 1_000_000, 6) * n
        if word == "seconds":
            return float(req.seconds or DEFAULT_SECONDS) * n
        raise ProviderError(f"fal.ai prices {m.label} per {unit}, which Studio cannot estimate; no quote is given.")

    async def estimate(self, req: GenRequest, acct: Account) -> Estimate:
        m = self._model(req.model_id)
        p = await self.price(m, acct)
        if p.currency != "USD":
            raise ProviderError(f"fal.ai prices {m.label} in {p.currency}; Studio quotes in USD only.")
        units = self.units(m, p.unit, req)
        cost = float((p.unit_price * Decimal(str(units))).quantize(Decimal("0.000001")))
        stamp = p.fetched_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
        return Estimate(cost_usd=cost, gpu_seconds=0.0, fetched_at=p.fetched_at,
                        basis=f"fal.ai price ${p.unit_price.normalize():f} per {p.unit} × {units:g}, fetched {stamp}",
                        price_source=f"fal.ai pricing API ({m.endpoint}), fetched {stamp}")

    # --- runs --------------------------------------------------------------------------------------
    def _input(self, m: FalModel, req: GenRequest) -> dict[str, Any]:
        f = m.inputs
        body: dict[str, Any] = {f["prompt"]: req.prompt}
        if "seed" in f and req.seed is not None:
            body[f["seed"]] = req.seed
        if "count" in f and req.count > 1:
            body[f["count"]] = req.count
        if "size" in f and req.width and req.height:
            body[f["size"]] = {"width": req.width, "height": req.height}
        if "seconds" in f and req.seconds:
            body[f["seconds"]] = str(int(round(req.seconds)))
        if "image" in f:
            ref = next((r for r in req.references if r.role in ("start_frame", "source", "identity")), None) \
                or (req.references[0] if req.references else None)
            if ref is None:
                raise ProviderError(f"{m.label} needs a picture to start from.")
            data = ref.load()
            body[f["image"]] = f"data:{ref.content_type or 'image/png'};base64,{base64.b64encode(data).decode()}"
        # Only the curated inputs above are sent: nothing from req.params passes through, so no field the
        # estimate did not price (image count, duration, resolution...) can change what fal.ai bills.
        return body

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle:
        m = self._model(req.model_id)
        est = await self.estimate(req, acct)  # the price the run is charged at (held for the hour)
        code, body = await self._http(acct).json("POST", f"{QUEUE_BASE}/{m.endpoint}", "queue", "the submission",
                                                 json=self._input(m, req))
        if code not in (200, 201, 202) or not isinstance(body, dict) or not body.get("request_id"):
            raise ProviderError(f"fal.ai refused the run: {self._said(code, body)}")
        urls = {k: check_url(body[k], "queue") for k in ("status_url", "response_url", "cancel_url") if body.get(k)}
        if not {"status_url", "response_url"} <= set(urls):
            raise ProviderError("fal.ai accepted the run but gave no status address.")
        ctx.progress("queued at fal.ai", 0.0)
        return Handle(id=str(body["request_id"]), data={**urls, "model_id": m.model_id, "cost_usd": est.cost_usd,
                                                         "submitted": time.time()})

    @staticmethod
    def _said(code: int, body: Any) -> str:
        import httpx
        return vendor_error(httpx.Response(code, json=body if body is not None else {}))

    async def status(self, handle: Handle, acct: Account) -> Status:
        m = self._model(handle.data["model_id"])
        http = self._http(acct)
        code, body = await http.json("GET", handle.data["status_url"], "queue", "the status request")
        if code not in (200, 202) or not isinstance(body, dict):
            raise ProviderError(f"fal.ai status could not be read: {self._said(code, body)}")
        st = body.get("status")
        if st in STATES:
            pos = body.get("queue_position")
            return Status(state=STATES[st], message=f"fal.ai queue position {pos}" if pos is not None else None)
        if st != "COMPLETED":
            raise ProviderError(f"fal.ai reported an unknown status {str(st)[:40]!r}.")
        wall = round(time.time() - float(handle.data.get("submitted") or time.time()), 3)
        if body.get("error"):
            return Status(state="failed", error=str(body["error"])[:2000], wall_s=wall, charged=False)
        code, result = await http.json("GET", handle.data["response_url"], "queue", "the result request")
        if code != 200 or not isinstance(result, dict):
            return Status(state="failed", error=self._said(code, result), wall_s=wall, charged=False)
        outputs = []
        for i, url in enumerate(self._urls(m, result)):
            data, ctype = await http.download(url)
            ctype = ctype or {"image": "image/png", "video": "video/mp4", "audio": "audio/mpeg"}[m.kind]
            ext = ctype.split("/")[-1].replace("jpeg", "jpg").replace("mpeg", "mp3")
            outputs.append(Output(kind=m.kind, content_type=ctype, filename=f"{m.name}-{i + 1}.{ext}", data=data,
                                  meta={"seed": result.get("seed"), "fal_request_id": handle.id}))
        if not outputs:
            return Status(state="failed", error="fal.ai finished but returned no file.", wall_s=wall, charged=True,
                          cost_usd=handle.data.get("cost_usd"))
        inference = (body.get("metrics") or {}).get("inference_time")
        return Status(state="succeeded", progress=1.0, outputs=outputs, cost_usd=handle.data.get("cost_usd"),
                      wall_s=wall, gpu_seconds=float(inference) if inference else None, charged=True)

    @staticmethod
    def _urls(m: FalModel, result: dict[str, Any]) -> list[str]:
        got = result.get(m.output)
        if isinstance(got, list):
            return [str(x["url"]) for x in got if isinstance(x, dict) and x.get("url")]
        if isinstance(got, dict) and got.get("url"):
            return [str(got["url"])]
        return []

    async def cancel(self, handle: Handle, acct: Account) -> None:
        url = handle.data.get("cancel_url")
        if url:
            await self._http(acct).json("PUT", url, "queue", "the cancel request")

    async def test(self, acct: Account) -> TestResult:
        if not acct.secret:
            return TestResult(ok=False, message="No fal.ai key is saved.")
        first = next(iter(self._models.values()))
        try:
            code, body = await self._http(acct).json("GET", PRICE_URL, "api", "the key check",
                                                     params={"endpoint_id": first.endpoint})
        except ProviderError as e:
            return TestResult(ok=False, message=str(e))
        if code == 200:
            return TestResult(ok=True, message="Connected: fal.ai accepted the key and its prices are readable.")
        if code in (401, 403):
            return TestResult(ok=False, message=f"fal.ai refused the key: {self._said(code, body)}")
        return TestResult(ok=False, message=f"fal.ai answered HTTP {code}: {self._said(code, body)}")
