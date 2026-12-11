# Proposal

## Why

Studio is meant to be open source and self-hostable, but today it only runs as a developer setup: there is
no production install path, no way for an outside author to ship a model vendor plugin, no evidence for the
claim that Studio makes the same model score higher, no visibility into failures, and the repository still
carries private material (personal agent commands, dev-box tooling, a Tailscale reference) and an Apache-2.0
`LICENSE` that contradicts the AGPL-3.0 decision. This change makes the repo safe and useful to open.

## What Changes

- **Self-hosting**: a production Compose file for one machine and a Helm chart for a cluster, both with
  migrations run before the new version serves, backups, health and readiness checks, and an upgrade-notes
  file per release; docs good enough to install from alone (O2).
- **Plugin SDK**: a small published Python package and template that let an outside author build, test and
  install a model vendor plugin implementing `estimate()`, `generate()` and `status()`, with a conformance
  test kit and licence metadata (O3).
- **Benchmarks**: a harness that runs the same model with a plain prompt and through the Studio pipeline on
  named public benchmarks (names and versions checked first), and publishes raw numbers, method and cost (O5).
- **Repo hygiene**: AGPL-3.0 `LICENSE` and SPDX headers checked in CI, DCO sign-off check, a public history
  with no private material, a third-party notices file and licence check (ffmpeg, OTIO, all dependencies),
  a contributor guide covering core, plugins and packs with a pack template, and a security pass with
  per-role authorisation tests and a disclosure policy.
- **Observability**: OpenTelemetry traces, metrics and structured logs from the API and workers, error
  reports to GlitchTip (Sentry protocol), all off unless the operator sets an endpoint (FND-10).
- **BREAKING**: the repository licence changes from Apache-2.0 to AGPL-3.0-or-later for core (packs
  CC-BY-4.0); the public repository starts from a fresh, scanned history.

Use cases delivered: O2, O3, O5 (plan items OSS-1, OSS-2, OSS-3, OSS-5, OSS-6, OSS-7, OSS-8, FND-10).

Out of scope: a hosted edition and its billing; a commercial `ee/` folder; SQLite or MySQL as the app
database (row-level security needs Postgres; O1's storage adapters stay for objects only); tool-plugin SDK
for editors and Blender (provider plugins only); a plugin marketplace; starter content packs (learning-loop,
OSS-4); running benchmarks on every commit (they cost money and run by hand with a quote).

## Capabilities

### New Capabilities
- `self-hosting`: installing, configuring, upgrading and backing up Studio on one machine or a cluster.
- `plugin-sdk`: building, testing, packaging and installing third-party generation provider plugins.
- `benchmarks`: measuring and publishing Studio's lift over plain prompts on public benchmarks.
- `repo-hygiene`: licence, sign-off, private-content, third-party notice, contributor and security rules the
  public repository keeps.
- `observability`: traces, metrics, logs and error reports from a running install, under operator control.

### Modified Capabilities
(none; `generation-providers` keeps its interface, the SDK packages it)

## Impact

- New: `deploy/compose.prod.yaml`, `deploy/helm/studio/`, `docs/self-hosting/`, `UPGRADING.md`,
  `packages/studio-plugin-sdk/`, `plugins/template-provider/`, `bench/`, `docs/benchmarks/`, `CONTRIBUTING.md`,
  `SECURITY.md`, `THIRD_PARTY_NOTICES.md`, `packs/_template/`, `.github/workflows/` (headers, DCO, licences,
  audit, compose and Helm smoke tests), `apps/api/studio/telemetry/`.
- Changed: `LICENSE` (AGPL-3.0), every source file gains an SPDX header, `.claude/` and `prototype/devbox/`
  leave the public tree.
- Dependencies: opentelemetry-sdk and instrumentations (Apache-2.0), sentry-sdk (MIT) for GlitchTip,
  `@opentelemetry/*` for the web server, reuse-tool or an equivalent header checker, pip-licenses,
  license-checker, gitleaks (CI only), Helm 3, kind or k3d (CI only).
- Depends on every earlier change; reads `generation-providers`, `evals`, `prompt-library`, `content-packs`,
  `roles-and-permissions`, `client-review` (public links), foundations jobs and auth.
