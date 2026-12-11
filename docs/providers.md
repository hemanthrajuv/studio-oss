# Generation providers

A **provider** connects Studio to something that makes pictures, video or sound: a hosted vendor (with
your own API key) or a GPU you run yourself (ComfyUI). Every keyframe, take and clip Studio generates goes
through one small contract, so adding a vendor never changes the rest of the app.

Studio ships three providers:

- `mock` - deterministic images, a short clip and a tone, no network or GPU. Used by tests and demos; listed
  only when `STUDIO_ENV` is `dev` or `test`, or when `STUDIO_ENABLE_MOCK=1`.
- `comfyui` - runs stored workflow templates on a ComfyUI server (see "ComfyUI" below).
- `fal` - fal.ai's hosted image and video models with the workspace's own fal.ai key, billed to that
  account (see "Hosted vendor: fal.ai" below).

## The contract

A provider is any object with these members (`studio/generation/providers/contract.py`):

| Member | What it does |
|---|---|
| `id`, `label` | Short name (`acme`) and the name people see. |
| `requires_account` | `True` when nothing runs until a workspace saves an account (key or URL). |
| `models() -> list[ModelSpec]` | The models offered. `model_id` is `<provider>:<name>`; each declares its `kind` (`image`, `video`, `audio`), `operations`, `max_refs`, whether it takes a seed or can be cancelled, and its price basis. |
| `async estimate(req, acct) -> Estimate` | Price (`cost_usd`) and/or `gpu_seconds` for a request, before anything runs. Every quote comes from here. |
| `async generate(req, acct, ctx) -> Handle` | Start the work and return a handle (an id plus any data `status` needs). |
| `async status(handle, acct) -> Status` | `state` (`queued`, `running`, `succeeded`, `failed`, `cancelled`), `progress`, `outputs` (bytes with a content type), the vendor's own `error` text, measured `cost_usd`, `gpu_seconds`, `wall_s`, `peak_vram_mb`, and `charged` (money was spent even if it failed). |
| `async cancel(handle, acct)` | Optional. Tell the vendor to stop. |
| `async test(acct) -> TestResult` | Does the saved account work? Return the vendor's real error when it does not. |

`GenRequest` carries `model_id`, `operation` (an open string: `image.generate`, `image.edit`,
`video.i2v`, `audio.music`, ...), `prompt`, `references` (each with a role, a signed URL and a `load()`
for its bytes), `seed`, `width`, `height`, `seconds`, `fps`, `count`, `mask` and free `params`.

The worker calls `generate()` once, then `status()` every second or two until the state is final, storing
outputs as project media and recording a `generation_runs` row with the cost and time. A failure the
provider marks `charged` is never retried automatically.

## A worked example

This plugin returns a solid-colour PNG. It is the mock provider cut down to its bones; the test suite
runs this exact code (`tests/test_gen_providers_doc.py`).

```python
import io

from studio.generation.providers.contract import (
    Account, Estimate, GenRequest, Handle, ModelSpec, Output, RunContext, Status, TestResult)


class SolidColourProvider:
    id = "solid"
    label = "Solid colour"
    requires_account = False

    def __init__(self):
        self._runs = {}

    def models(self):
        return [ModelSpec(model_id="solid:png", label="Solid PNG", kind="image",
                          operations=["image.generate"], supports_cancel=True, price_basis="free")]

    async def estimate(self, req: GenRequest, acct: Account) -> Estimate:
        return Estimate(cost_usd=0.0, gpu_seconds=0.0, basis="free")

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle:
        ctx.progress("painting", 0.0)
        handle = Handle(id=str(len(self._runs) + 1))
        self._runs[handle.id] = req
        return handle

    async def status(self, handle: Handle, acct: Account) -> Status:
        from PIL import Image
        req = self._runs[handle.id]
        shade = (req.seed or 0) % 256
        buf = io.BytesIO()
        Image.new("RGB", (req.width or 64, req.height or 64), (shade, shade, shade)).save(buf, "PNG")
        return Status(state="succeeded", progress=1.0, wall_s=0.0,
                      outputs=[Output(kind="image", content_type="image/png",
                                      filename="solid.png", data=buf.getvalue())])

    async def cancel(self, handle: Handle, acct: Account) -> None:
        self._runs.pop(handle.id, None)

    async def test(self, acct: Account) -> TestResult:
        return TestResult(ok=True, message="connected")


async def demo():
    p = SolidColourProvider()
    acct = Account(provider_id=p.id)
    req = GenRequest(model_id="solid:png", operation="image.generate", seed=128, width=32, height=32)
    quote = await p.estimate(req, acct)
    handle = await p.generate(req, acct, RunContext())
    result = await p.status(handle, acct)
    return quote, result
```

## Installing a plugin

Publish the class from a package and register it under the `studio.providers` entry point:

```toml
[project.entry-points."studio.providers"]
solid = "solid_studio:SolidColourProvider"
```

Install the package into the API and worker environment and restart both. The provider's models then
appear in the model catalogue (Settings → Models), available once the provider is configured in
Settings → Providers. A provider that fails to import is listed as unavailable with its error; the app
still starts and its models cannot be chosen.

Plugins run inside the API and the worker with full access to them. Only the operator installs plugins;
there is no upload path. `python -m studio.generation.providers list` shows what loaded.

## Credentials

Keys are saved per workspace in `provider_accounts`, encrypted with AES-256-GCM under a key derived (HKDF)
from `STUDIO_SECRET_KEY`. They are decrypted only in the worker and the test endpoint, never returned by
the API (only the last four characters and when they were saved), and redacted from every log line.

- Changing `STUDIO_SECRET_KEY`: set `STUDIO_OLD_SECRET_KEY` to the old value and run
  `python -m studio.generation.providers rotate-key`.
- Losing `STUDIO_SECRET_KEY` makes saved keys unreadable; the test button says so and owners re-enter them.

## ComfyUI

The `comfyui` provider runs workflow templates on a ComfyUI server whose base URL is saved as the
workspace's ComfyUI account (`{"base_url": "http://127.0.0.1:8188"}`). A template is an API-format graph
plus a `bindings` block naming which node input receives the prompt, seed, size, length, reference images
and mask, and which node holds the output. Built-in templates live in
`studio/generation/providers/comfyui/workflows/`; workspaces add their own in Settings → Providers. Each
template appears in the catalogue as `comfyui:<template>`. Runs report progress over ComfyUI's WebSocket,
the wall time, and the observed peak GPU memory (polled from `/system_stats` once a second). Estimates are
free with the GPU time averaged over the template's last ten runs.

## Provider addresses and the host allowlist

A workspace's ComfyUI address is checked when it is saved and again before every call: only `http` and
`https`, no user name or password in the address, and every address its host name resolves to must be a
public one. The connection then goes to the checked IP (the host name is still sent for TLS and in the
`Host` header), redirects are not followed, and proxy settings are ignored, so a later DNS change cannot
point the call somewhere else. Errors name the problem in general terms ("the connection was refused");
the upstream response body goes only to the server log.

A ComfyUI on a private network, such as a GPU machine on your LAN or VPN, is allowed only when the operator lists it in
`STUDIO_PROVIDER_HOST_ALLOWLIST` (comma-separated host names, IPs or CIDR ranges), for example
`STUDIO_PROVIDER_HOST_ALLOWLIST=gpu-box.lan,10.8.0.0/16`. An allowlisted host name may resolve to
private or loopback addresses; link-local (cloud metadata), multicast and reserved addresses still need
their own IP or range listed.

## Hosted vendor: fal.ai (price and queue API)

Confirmed from fal.ai's public docs on 2026-12-10 for takes-and-edits task 8.1, before the `fal` provider
is built (8.2). Both APIs exist, so the vendor stays fal.ai. Every call sends
`Authorization: Key <FAL_KEY>` (the workspace's own key; Studio never ships one).

| Purpose | Method and URL | Docs |
|---|---|---|
| Price | `GET https://api.fal.ai/v1/models/pricing?endpoint_id=<id>[,<id>...]` | [Pricing](https://fal.ai/docs/platform-apis/v1/models/pricing) |
| Submit | `POST https://queue.fal.run/<owner>/<app>[/<sub-endpoint>]` (body: the model's input JSON) | [Queue](https://fal.ai/docs/model-apis/model-endpoints/queue) |
| Status | `GET https://queue.fal.run/<owner>/<app>/requests/<request_id>/status` (`?logs=1` for logs) | [Queue](https://fal.ai/docs/model-apis/model-endpoints/queue) |
| Result | `GET https://queue.fal.run/<owner>/<app>/requests/<request_id>` | [Queue](https://fal.ai/docs/model-apis/model-endpoints/queue) |
| Cancel | `PUT https://queue.fal.run/<owner>/<app>/requests/<request_id>/cancel` | [Queue](https://fal.ai/docs/model-apis/model-endpoints/queue) |

Price. `endpoint_id` takes 1 to 50 ids, comma-separated or repeated. The answer is
`{"prices": [{"endpoint_id", "unit_price", "unit", "currency"}], "next_cursor", "has_more"}`; `unit` is
what one `unit_price` buys (`image`, `video`, or a compute unit), so the estimate multiplies by the count
of that unit the request makes. Errors (400, 401, 404, 429) carry `{"error": {"type", "message",
"docs_url", "request_id"}}`. The docs list no separate cost-estimate endpoint: Studio computes the
estimate from the unit price and caches the price for at most an hour in `vendor_prices`. When the price
call fails there is no quote, so no paid run starts.

Queue. Submit answers with `request_id`, `status_url`, `response_url`, `cancel_url` and
`queue_position`; the provider keeps those URLs in the run's `provider_handle` and calls them as given.
If it has to build them, they use only `<owner>/<app>`: a URL with the sub-endpoint before `/requests/`
returns 405. Status is `IN_QUEUE`, `IN_PROGRESS` or `COMPLETED` (with `error` and `error_type` on a
failed run, and `metrics.inference_time` when done). Cancel answers 200 `{"status": "OK"}` (removed
from the queue), 202 `{"status": "CANCELLATION_REQUESTED"}` (already running), 400
`{"status": "ALREADY_COMPLETED"}` or 404 `{"status": "NOT_FOUND"}`; the provider treats 400 as
"finished, fetch the result" and the others as cancelled.

Provider `fal` (`studio/generation/providers/fal/`): its models are the curated list in `fal_models.yaml`
(`fal:<name>`, with the endpoint id, kind, operations, inputs and the expected price unit). Without a saved
key they are listed as not available ("add your key"). The estimate is fal's unit price × the request's
units (images, megapixels, seconds or videos); the price is kept per workspace in `vendor_prices` and
reused for at most an hour, and the quote's basis names the unit price and when it was fetched. Every call
goes to fal's own hosts only (`api.fal.ai`, `queue.fal.run`, and `fal.media` hosts for result files),
checked before connecting and called on the address `netguard` vetted, with redirects off; the key is sent
only to the price API and the queue, never to file hosts, and is redacted from logs.
