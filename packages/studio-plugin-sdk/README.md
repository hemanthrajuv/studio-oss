<!-- SPDX-License-Identifier: MIT -->
# studio-plugin-sdk

Build, test and package generation provider plugins for Studio. MIT-licensed, so your plugin can carry
any licence you choose.

- `studio_plugin_sdk`: the provider interface (`Provider`: `estimate`, `generate`, `status`, optional
  `cancel`, `test`) and its types (`GenRequest`, `Estimate`, `Handle`, `Status`, `Output`, `ProviderError`,
  ...), plus `PluginManifest`, the declaration Studio checks before it loads a plugin.
- `studio_plugin_sdk.testing`: the conformance kit. Subclass `ContractTests` with your provider and a few
  `Case`s answered from recorded HTTP; pytest then checks the contract with the network blocked: no
  network, quote before paid work, job ids, status transitions, real error messages, cancellation.

Studio imports these same definitions, so a plugin built against SDK 1.x matches any Studio that ships
SDK 1.x. Start from `plugins/template-provider/` and read `docs/plugins/provider-guide.md` in the Studio
repository.
