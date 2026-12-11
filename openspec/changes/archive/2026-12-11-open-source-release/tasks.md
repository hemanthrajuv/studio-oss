# Tasks

## 1. Licence, headers and sign-off

- [x] 1.1 Replace `LICENSE` with AGPL-3.0, add `packs/LICENSE` (CC-BY-4.0), and write `scripts/check_headers.py` with the per-folder SPDX rules from design; verify its pytest: a file without a header and a pack file with the core licence both fail, correct files pass
- [x] 1.2 Add SPDX headers to every existing source file and a CI job running the header check; verify the check passes on the tree and fails on a test commit without a header
- [x] 1.3 DCO GitHub Action checking `Signed-off-by` matches each PR commit author; verify on a test PR that an unsigned commit fails naming it

## 2. Private material and notices

- [x] 2.1 Neutralise private strings in code (TTS error message, dev-box hostnames to env vars with neutral defaults) and make the demo seed use generated media only; verify the private-material scan (2.2) finds no VPN address, VPN host name or private host name in the tree, a case-insensitive grep for the VPN product name, its domain and the dev-box host name outside `.wolf/` and `.claude/` matches only this change's own planning documents, and seed tests pass
- [x] 2.2 Custom scan rules (Tailscale 100.64.0.0/10, `*.ts.net`, personal hostnames, non-project emails) for gitleaks plus a PR workflow; verify a fixture file with each pattern is caught and the current tree (minus excluded paths) is clean
- [x] 2.3 `scripts/export-public.sh`: copy tracked files minus the exclude list, run the scans, fail on findings, create a fresh single-commit repo, write the scan report; verify a dry run produces an export with no `.claude/`, `.wolf/`, `prototype/devbox/` or `data/` and a zero-finding report
- [x] 2.4 `scripts/notices.py` generating `THIRD_PARTY_NOTICES.md` (Python, web, ffmpeg build, OTIO, plugin manifests, sample media with licence) and a CI licence-allowlist check that also diffs the notices; verify pytest: a fake dependency with a disallowed licence fails naming it; regenerated notices match

## 3. Contributor guide, pack template and security policy

- [x] 3.1 `CONTRIBUTING.md` (core vs provider plugin vs tool plugin vs pack, tests, sign-off) and `packs/_template/` in the content-packs format with an example entry and test; verify the content-pack checker validates the template and its test passes in `make test`
- [x] 3.2 `SECURITY.md` with private reporting address and response times; verify the file is linked from README and CONTRIBUTING

## 4. Security pass

- [x] 4.1 `PERMISSION_MAP` covering every route and per-route minimal-input factories; matrix test calling every route as each role and an outsider; verify the suite passes and adding an unmapped dummy route makes it fail naming the route
- [x] 4.2 Rate limits for client review links, MCP/API tokens and uploads per user, and SSRF guard (private ranges denied) on reference-URL fetches; verify pytest for each limit and for a fetch to 10.0.0.1 and 169.254.169.254 being refused
- [x] 4.3 Security review checklist `docs/security/review-2026.md` (secrets at rest and in logs, rate limits, uploads, CSRF/Origin, signed URLs, SSRF) with a linked test per item; CI `pip-audit`, `pnpm audit --audit-level high` and Trivy on release images; verify CI is green and a pinned vulnerable test package fails the audit job (security.yml green on GitHub, Actions run 48791934331 on the private repository)

## 5. Observability

- [x] 5.1 `studio.telemetry.setup()` with OTLP exporters only when configured, FastAPI/SQLAlchemy/psycopg/httpx instrumentation, attribute deny list; verify pytest with an in-memory exporter: no exporter configured → no spans exported and no outbound socket; sign-in span has no email, cookie or password
- [x] 5.2 Job trace propagation (`traceparent` in job input, worker child span) and job/queue metrics per kind and pool; verify pytest: a failing render job shares the trace id of the request that enqueued it and the queue depth gauge rises when render jobs wait
- [x] 5.3 Structured JSON logs with trace, request and job ids and a redaction processor; verify pytest: a job error line carries job and trace ids and a logged token is redacted
- [x] 5.4 Sentry-protocol error reporting only when `SENTRY_DSN` is set, with `before_send` scrubbing; verify pytest with a local fake collector: one report with release and trace id and no body, cookie or auth header
- [x] 5.5 Compose `observability` profile (otel-lgtm, GlitchTip) and web server OpenTelemetry setup; verify on the dev box that a request trace appears in Grafana Tempo and a forced error appears in GlitchTip, documented in `docs/self-hosting/observability.md`

## 6. Self-hosting

- [x] 6.1 Config validation at boot naming missing required settings, schema-head guard, and `GET /api/ready` (db, object store probe, schema); verify pytest: missing secret key refuses start; db down → not ready naming the database while health stays ok; schema behind → refuses start
- [x] 6.2 `deploy/compose.prod.yaml` with one-shot `migrate`, api, three workers, web, optional `caddy` profile, `.env.example`; verify a CI job brings the stack up from images, sign-up page loads and `/api/ready` is ready
- [x] 6.3 Helm chart (api, web, per-pool workers, pre-install/upgrade migration Job, ingress, existingSecret, bundled CloudNativePG option); verify `helm lint` and a kind smoke test installs, becomes ready, and upgrades across a release with a new migration
- [x] 6.4 `studio doctor` with `upgrade.yaml` and `UPGRADING.md`; verify pytest: an env missing a newly required setting is reported with its upgrade-note link
- [x] 6.5 `backup.sh` and `restore.sh` (pg_dump + object sync); verify a CI job restores into a fresh stack and finds the seeded project and a working media URL
- [x] 6.6 `docs/self-hosting/` (compose, Helm, settings, upgrades, backups, observability); verify by following the compose guide verbatim on a clean VM on the dev box to a working sign-up

## 7. Plugin SDK

- [x] 7.1 Create `packages/studio-plugin-sdk` (MIT) and move the provider interface types there; the app imports them from the SDK; verify generation-core's existing provider tests pass unchanged and a test asserts app and SDK types are the same objects
- [x] 7.2 Entry-point discovery with manifest checks (SDK major, licence present) and `GET /api/admin/plugins` (owner) listing loaded and skipped plugins with reasons; verify pytest with a good, a broken and a licence-less fixture plugin
- [x] 7.3 Conformance test kit (`studio_plugin_sdk.testing`) with network blocked and recorded fixtures, including the "quote before paid work" rule; verify it passes for the mock provider and fails for a fixture plugin that skips estimate
- [x] 7.4 `plugins/template-provider` (MIT-0) passing the kit, and `docs/plugins/provider-guide.md`; verify CI copies and renames the template, runs its tests, installs it into the API image and sees it in `/api/admin/plugins`
- [x] 7.5 "Installed plugins" section in Settings for owners; verify Playwright shows the template plugin with its licence and a skipped plugin with its reason

## 8. Benchmarks

- [x] 8.1 `bench/register.yaml` and the CLI refusing unchecked entries; record GenEval and the ArcFace cast-set check after verifying names, versions and licences; verify pytest for refusal and that both entries have `checked_on`
- [x] 8.2 Paired runner (plain vs Studio arm with library prompt, presets and rubric retry; same model, seed, settings), estimate with `--yes` required; verify pytest on `bench/fixtures/tiny` with the mock provider: each item has both scores, no run without `--yes`, no network
- [x] 8.3 Results writer (`items.jsonl`, `summary.json` with paired bootstrap CI, `method.md`) and generated `docs/benchmarks/index.md`; verify pytest on fixture results, including a negative-lift run published the same way
- [x] 8.4 Moved to change first-real-runs (needs the GPU and a library prompt for object scenes with its eval first; ArcFace is dropped from the first benchmark because its weights are non-commercial; first-real-runs 2.1-2.2)

## 9. Release

- [x] 9.1 Moved to change first-real-runs (needs the owner's final go to publish images and the chart; first-real-runs 3.1)
- [x] 9.2 Moved to change first-real-runs (needs the owner's final go to create the public repository; first-real-runs 3.2)

## Workflow follow-up

- Archive the change after the public repository is live and verified.
