# SPDX-License-Identifier: MIT-0
"""A template provider for an imaginary image vendor at https://api.vendor.example.

The vendor's API, as this template assumes it (replace with your vendor's):

    GET  /v1/account                 200 {"ok": true}                          (test the key)
    POST /v1/jobs                    200 {"id": "job-1"}                       starts paid work
    GET  /v1/jobs/{id}               200 {"state": "queued|running|done|error", "progress": 0.4,
                                          "images": ["https://cdn.vendor.example/a.png"], "error": "...",
                                          "cost_usd": 0.04}
    POST /v1/jobs/{id}/cancel        200 {}
    GET  <image url>                 the image bytes

Rules the Studio contract asks of every provider (the SDK's conformance kit checks them):
- estimate() before anything runs, from the vendor's published price;
- generate() never starts paid work without an accepted quote (ctx.quote_id);
- errors carry the vendor's own words (ProviderError(message));
- status() moves forward only and a success carries its outputs.
"""
from __future__ import annotations

import httpx
from studio_plugin_sdk import (
    Account, Estimate, GenRequest, Handle, ModelSpec, Output, PluginManifest, ProviderError, RunContext, Setting,
    Status, TestResult)

BASE_URL = "https://api.vendor.example"
OUTPUT_DOMAIN = "vendor.example"  # results are downloaded only from https hosts under this domain
PRICE_PER_IMAGE_USD = 0.04  # the vendor's published price; say where it comes from in `price_source`
STATES = {"queued": "queued", "running": "running", "done": "succeeded", "error": "failed", "cancelled": "cancelled"}


class TemplateProvider:
    id = "template"
    label = "Template vendor"
    requires_account = True

    manifest = PluginManifest(
        name="template", version="0.1.0", sdk=">=1,<2", licence="MIT-0", capabilities=["image"],
        settings=[Setting(key="api_key", label="API key", secret=True)],
        model_licences={"template:image": "Vendor terms of service (replace with the model's real licence)"},
        homepage="https://vendor.example")

    def models(self) -> list[ModelSpec]:
        return [ModelSpec(model_id="template:image", label="Template image", kind="image",
                          operations=["image.generate"], max_refs=0, supports_seed=True, supports_cancel=True,
                          price_basis=f"${PRICE_PER_IMAGE_USD:.2f} per image")]

    # --- helpers -------------------------------------------------------------------------------------------
    # The vendor address is fixed in code, never taken from workspace settings: a URL a workspace can type
    # would let it make the worker call internal addresses (SSRF). If your vendor really has per-customer
    # addresses, check them with Studio's network guard before use, as the built-in ComfyUI provider does.
    def _client(self, acct: Account) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=BASE_URL, timeout=60, follow_redirects=False,
                                 headers={"Authorization": f"Bearer {acct.secret or ''}"})

    @staticmethod
    def _output_url(url: str) -> str:
        """Only fetch results from the vendor's own HTTPS hosts; the key is never sent there."""
        u = httpx.URL(url)
        if u.scheme != "https" or not (u.host == OUTPUT_DOMAIN or u.host.endswith("." + OUTPUT_DOMAIN)):
            raise ProviderError(f"vendor returned an output address outside {OUTPUT_DOMAIN}: {u.host}")
        return url

    @staticmethod
    def _error(r: httpx.Response) -> ProviderError:
        try:
            body = r.json()
            message = body.get("error") or body.get("message") or r.text
        except ValueError:
            message = r.text
        return ProviderError(f"vendor said ({r.status_code}): {message}".strip())

    # --- the contract --------------------------------------------------------------------------------------
    async def estimate(self, req: GenRequest, acct: Account) -> Estimate:
        cost = round(PRICE_PER_IMAGE_USD * req.count, 6)
        return Estimate(cost_usd=cost, basis=f"{req.count} × ${PRICE_PER_IMAGE_USD:.2f}",
                        price_source="vendor price list (replace with the page you read it from)")

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle:
        if ctx.quote_id is None:  # paid work only after the person accepted a quote
            raise ProviderError("no accepted quote for this run; nothing was started")
        async with self._client(acct) as c:
            r = await c.post("/v1/jobs", json={"prompt": req.prompt, "seed": req.seed, "n": req.count,
                                               "width": req.width, "height": req.height})
        if r.status_code >= 400:
            raise self._error(r)
        job_id = str(r.json().get("id") or "")
        if not job_id:
            raise ProviderError("vendor accepted the job but returned no id")
        ctx.progress("Submitted", 0.0)
        return Handle(id=job_id)

    async def status(self, h: Handle, acct: Account) -> Status:
        async with self._client(acct) as c:
            r = await c.get(f"/v1/jobs/{h.id}")
            if r.status_code >= 400:
                raise self._error(r)
            body = r.json()
            state = STATES.get(body.get("state", ""), "running")
            if state == "failed":
                return Status(state="failed", error=f"vendor said: {body.get('error') or 'no reason given'}",
                              charged=bool(body.get("cost_usd")), cost_usd=float(body.get("cost_usd") or 0))
            if state != "succeeded":
                return Status(state=state, progress=body.get("progress"))
            outputs = []
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as dl:  # no API key on downloads
            for i, url in enumerate(body.get("images") or []):
                img = await dl.get(self._output_url(url))
                if img.status_code >= 400:
                    raise self._error(img)
                outputs.append(Output(kind="image", content_type=img.headers.get("content-type", "image/png"),
                                      filename=f"template_{i}.png", data=img.content))
        cost = float(body.get("cost_usd") or 0)
        return Status(state="succeeded", progress=1.0, outputs=outputs, cost_usd=cost, charged=cost > 0)

    async def cancel(self, h: Handle, acct: Account) -> None:
        async with self._client(acct) as c:
            r = await c.post(f"/v1/jobs/{h.id}/cancel")
        if r.status_code >= 400:
            raise self._error(r)

    async def test(self, acct: Account) -> TestResult:
        async with self._client(acct) as c:
            r = await c.get("/v1/account")
        return TestResult(ok=r.status_code == 200, message="Key works." if r.status_code == 200 else
                          str(self._error(r)))
