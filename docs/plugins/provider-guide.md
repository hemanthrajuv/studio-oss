<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Writing a provider plugin

A provider plugin connects Studio to an image, video or audio vendor. It is an ordinary Python package
that Studio finds through an entry point. Studio's core ships only the mock provider and local ComfyUI;
every paid vendor is a plugin the operator chooses to install.

You need: Python 3.12, [uv](https://docs.astral.sh/uv/), and the SDK, `packages/studio-plugin-sdk`
(MIT). The template, `plugins/template-provider`, is MIT-0: copy it and license your plugin as you like.

## 1. Start from the template

```bash
cp -R plugins/template-provider ../studio-provider-acme
cd ../studio-provider-acme
mv src/studio_provider_template src/studio_provider_acme
```

Rename everywhere: the package (`studio-provider-template` → `studio-provider-acme`), the module
(`studio_provider_template` → `studio_provider_acme`), the entry point name and the provider `id` and
manifest `name` (`template` → `acme`), and model ids (`template:image` → `acme:<model>`). Model ids always
start with the provider id and a colon. `scripts/check-plugin-template.sh` shows the exact renames.

## 2. Declare the plugin

```toml
[project.entry-points."studio.providers"]
acme = "studio_provider_acme:AcmeProvider"     # a class (built with no arguments) or an instance
```

The provider class carries a manifest. Studio refuses to load a plugin without one, without a licence, or
whose `sdk` range does not contain the SDK version Studio ships; it lists such plugins as skipped, with the
reason, in Settings → Installed plugins (`GET /api/admin/plugins`, workspace owners).

```python
manifest = PluginManifest(
    name="acme", version="1.0.0", sdk=">=1,<2", licence="Apache-2.0",   # your plugin's own licence
    capabilities=["image"],                                              # image, video, audio, edit, upscale
    settings=[Setting(key="api_key", label="API key", secret=True)],
    model_licences={"acme:sprite-2": "Acme model terms: commercial use allowed"},
)
```

`model_licences` is shown to workspace owners next to the plugin, so say plainly what the models' terms
allow.

## 3. Implement the contract

| Method | Returns | Rule |
|---|---|---|
| `models()` | `list[ModelSpec]` | what the vendor offers, with operations (`image.generate`, `video.i2v`, ...) and a price basis |
| `estimate(req, acct)` | `Estimate` | the price (and GPU time) before anything runs; name your price source |
| `generate(req, acct, ctx)` | `Handle` | starts the work; **raise `ProviderError` when `ctx.quote_id` is None and the work costs money** |
| `status(handle, acct)` | `Status` | `queued` → `running` → `succeeded` / `failed` / `cancelled`, never backwards; a success carries its outputs |
| `cancel(handle, acct)` | `None` | optional; tell the vendor to stop |
| `test(acct)` | `TestResult` | does the saved key work? |

Errors carry the vendor's own words (`ProviderError("vendor said (402): insufficient credit")`), and
`charged=True` when the failure still cost money. Studio shows them to the person as they are.

Security rules:

- Never take a URL from workspace settings and call it. A setting a workspace can type would let it make
  your plugin call internal addresses. Keep the vendor address in code; download results only from the
  vendor's own HTTPS hosts (the template's `_output_url`), and never send the API key there.
- Never log the key. `Account.secret` is excluded from serialisation; keep it that way in your own models.
- Do not follow redirects to other hosts.

## 4. Test it offline with the conformance kit

Record each vendor exchange once by hand into a cassette (JSON; see `studio_plugin_sdk.testing.recorded`)
and mark the request that starts paid work with `"paid": true`. Then:

```python
from studio_plugin_sdk.testing import Case, ContractTests

class TestAcmeContract(ContractTests):
    provider = AcmeProvider
    cases = [
        Case(request=..., cassette="tests/cassettes/ok.json"),
        Case(request=..., cassette="tests/cassettes/error.json", expect="failed", error_contains="credit"),
        Case(request=..., cassette="tests/cassettes/cancel.json", cancel=True),
    ]
```

pytest then checks six rules, one test each, with the network blocked: **no network**, **quote before paid
work**, **job ids**, **status transitions**, **real error messages** and **cancellation**. A request missing
from a cassette fails "no network"; a paid call made without a quote fails "quote before paid work".

```bash
uv venv && uv pip install -e path/to/studio/packages/studio-plugin-sdk -e '.[test]'
uv run pytest
```

Never commit a real key or customer data in a cassette.

## 5. Install it

The operator installs plugins into the API and worker images; there is no upload path in the app.

```dockerfile
FROM studio-api:<version>
USER root
RUN uv pip install --python /srv/apps/api/.venv/bin/python studio-provider-acme==1.0.0
USER studio
```

Use the same image for the API and the workers, restart them, and check Settings → Installed plugins. A
workspace owner then saves an account (the key) under Settings → Providers and uses Test.

## Versioning

The SDK follows semantic versioning. Studio ships one SDK version; declare `sdk=">=1,<2"` to accept every
1.x. A new SDK major means a contract change, listed in `UPGRADING.md`.
