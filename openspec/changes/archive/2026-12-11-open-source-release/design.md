# Design

## Context

Foundations ships `deploy/compose.yaml` for local runs, `/api/health`, Alembic migrations, the job queue and
the `require(permission)` dependency; generation-core defines the provider interface (`estimate()`,
`generate()`, `status()`) and ships the mock and local ComfyUI providers; learning-loop owns evals, rubrics,
prompt library and the content-pack format and checker. The private repo today has 7 commits; its history
contains `.claude/` (personal commands, skills, settings), `prototype/devbox/` (dev-box TTS tooling), a
"Tailscale" error string in `prototype/server/tts.py`, `data/` sample DB and objects, and an Apache-2.0
`LICENSE`. See proposal.md for why.

## Goals / Non-Goals

**Goals:** install from docs alone; plugins without forking; honest, repeatable lift numbers; a public repo
that cannot leak private history; zero outbound telemetry by default.

**Non-Goals:** hosted multi-region ops, autoscaling policies, a GUI installer, paid support tooling.

## Decisions

### Public history: fresh export, not rewrite
The public repo is created from a scanned tree as a new root commit (`scripts/export-public.sh`): copy
`git ls-files` minus an exclude list (`.claude/`, `.wolf/`, `prototype/devbox/`, `data/`, `craft/` private
notes unless cleared, any media without a licence entry), run gitleaks plus custom rules (Tailscale
`100.64.0.0/10` addresses, `*.ts.net`, personal host names and handles (kept only as SHA-256 hashes), emails other than the
project's), fail on any finding, then `git init` + one signed-off commit. The private repo keeps its full
history. *Alternative:* `git filter-repo` on the existing history. Rejected: one missed blob leaks forever;
a fresh root has nothing to miss. The same custom rules run on every public pull request.
Code changes before export: the TTS error message becomes "can't reach the voice server", dev-box hostnames
move to env vars with neutral defaults, and the demo seed uses generated media only (no THE COUNT stills
unless released CC0).

### Licence headers and DCO
`LICENSE` replaced by AGPL-3.0 text; `packs/LICENSE` CC-BY-4.0; `REUSE.toml`-style rules checked by
`scripts/check_headers.py`: SPDX `AGPL-3.0-or-later` under `apps/` and `bench/`, `MIT` under
`packages/studio-plugin-sdk/`, `MIT-0` under `plugins/template-provider/` (so authors can license their plugins
as they like, stated in the guide), `CC-BY-4.0` under `packs/`. DCO: a GitHub Action checks every commit in a PR has a `Signed-off-by`
matching the author.

### Third-party notices
`scripts/notices.py` merges `pip-licenses --format=json` (API, SDK), `license-checker --json` (web),
container OS packages that are shipped (ffmpeg build flags recorded from `ffmpeg -version`), and each
discovered plugin manifest's licence into `THIRD_PARTY_NOTICES.md`; CI regenerates and diffs it. Allowed
list: MIT, BSD-2/3, Apache-2.0, ISC, MPL-2.0, LGPL-2.1+/3 (dynamic or separate process), GPL-2.0+/3 only for
separate programs (ffmpeg), AGPL-3.0, PSF, CC0, CC-BY-4.0. OTIO (Apache-2.0) is listed; HyperFrames is noted
as not shipped.

### Self-hosting
- `deploy/compose.prod.yaml`: `postgres:17` (volume), `migrate` one-shot service (`alembic upgrade head`)
  that `api`, `worker-llm`, `worker-gen`, `worker-render` and `web` depend on with
  `condition: service_completed_successfully`; optional `caddy` profile for automatic HTTPS; images
  `ghcr.io/<org>/studio-api` and `studio-web` tagged by release. `.env.example` lists every setting with
  required ones marked.
- `deploy/helm/studio/`: Deployments `api`, `web`, `worker` (one per pool from `values.workers`), a
  pre-install/pre-upgrade hook Job for migrations, Service + Ingress, `existingSecret` for secrets, optional
  CloudNativePG `Cluster` when `postgres.bundled=true` else `database.url`, object storage via S3 settings or
  a PVC. `helm lint` and a kind install smoke test in CI.
- Startup guard: the API compares `alembic current` with the code's head and refuses to start when behind;
  config validation lists missing required settings at boot.
- `GET /api/health` (liveness, exists) and new `GET /api/ready` (db, object store write/read probe,
  schema at head) — unauthenticated, no tenant data.
- `studio doctor --env .env` (`python -m studio.doctor`): checks required settings against the release's
  `upgrade.yaml` manifest, database reachability and schema, object store, provider plugins; prints links
  into `UPGRADING.md`. Each release adds a section to `UPGRADING.md` and an entry in `upgrade.yaml`.
- Backup: `deploy/scripts/backup.sh` (pg_dump custom format + object store sync to a dated folder or
  bucket) and `restore.sh`; a CI job restores a backup into a fresh compose stack and checks a seeded
  project and a media URL.

### Plugin SDK
`packages/studio-plugin-sdk` is MIT-licensed (an AGPL SDK would bind every vendor plugin); it holds only
interfaces and the test kit, no core logic. It contains the provider
`Protocol`, `GenerationRequest`, `Quote`, `JobStatus`, `ProviderError`, `PluginManifest`, moved out of
`apps/api/studio/generation/` so the app imports them from the SDK (single source; generation-core's
behaviour unchanged). Discovery: `importlib.metadata.entry_points(group="studio.providers")` at app and
worker start; manifest `sdk: ">=1,<2"` checked; failures recorded in `plugin_load_errors` (in-memory) and
shown on the admin page (`GET /api/admin/plugins`, permission `workspace.manage`). Test kit:
`studio_plugin_sdk.testing` pytest plugin with contract tests and a `recorded_http` fixture (vcrpy-style
cassettes; network blocked with `pytest-socket`). Template `plugins/template-provider` (MIT-0) implements a
fake vendor against cassettes and passes the kit. Guide `docs/plugins/provider-guide.md`.

### Benchmarks
`bench/` CLI (`python -m bench run <benchmark> --model <m> --limit N --yes`): `bench/register.yaml` entries
`{name, version, source_url, licence, scorer, checked_on, checked_by}`; runs refuse unchecked entries. Each
benchmark adapter yields items `{id, prompt, refs?}` and a scorer; the Studio arm builds the prompt through
the prompt library's live prompt for the model and scenario, preset chips from installed packs, and a
rubric-retry (evals judge, max 2 retries), all through generation-providers; the plain arm sends the item
prompt as is; same seed and settings. Estimate from providers' `estimate()` × items × arms × (1 + retries);
`--yes` required. Output `bench/results/<date>-<benchmark>-<model>/` with `items.jsonl` (both scores,
retries, cost), `summary.json` (means, paired bootstrap 95% CI of the lift), `method.md` (versions, Studio
commit, prompts and pack versions). `docs/benchmarks/index.md` is generated from summaries. First targets
(verified before running): GenEval (image prompt adherence) and a fixed cast-set ArcFace identity check;
VBench later. Harness tests use the mock provider and `bench/fixtures/tiny` (5 items, deterministic scorer).

### Observability
`studio.telemetry.setup()` called by the API app factory and the worker: OpenTelemetry SDK with OTLP
exporter only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (standard env vars); instrumentations for FastAPI,
SQLAlchemy, psycopg, httpx. Job trace propagation: enqueue stores `traceparent` in `jobs.input._trace`;
the worker starts the job span as its child. Span attributes: `studio.company_id`, `studio.project_id`,
`studio.job.kind`, `studio.job.pool`; a span processor drops attributes matching a deny list (email,
password, cookie, authorization, prompt). Metrics: request duration histogram per route template, job
duration and failures per kind/pool, queue depth gauge per pool (sampled from `jobs`). Logs: `structlog`
JSON with `trace_id`/`span_id`, `request_id`, `job_id`; redaction processor for known secret keys and
`Bearer`/token patterns. Errors: `sentry-sdk` initialised only when `SENTRY_DSN` is set (GlitchTip accepts
it), `send_default_pii=False`, `before_send` strips request bodies, cookies and auth headers, tags release
and trace id. Compose profile `observability` adds `grafana/otel-lgtm` (Apache-2.0) and `glitchtip`;
Helm values document external endpoints. The web server (Next.js) uses plain `@opentelemetry/sdk-node` behind the same env var.

### Security pass
- Authorisation matrix test: enumerate FastAPI routes; each must appear in `PERMISSION_MAP` (route →
  permission or `public`/`member`); seed one user per role in a company plus an outsider company; call every
  route with minimal valid input per role and assert allowed → not 403/404, denied → 403 (or 404 across
  tenants). A route missing from the map fails.
- Review checklist `docs/security/review-2026.md` covering secrets (provider keys encrypted at rest with
  `STUDIO_SECRET_KEY`-derived key, never logged or returned), rate limits (sign-in exists; add for client
  review links, MCP tokens, uploads per user), upload checks (foundations signature sniffing, size caps),
  SSRF on reference-URL fetches (deny private ranges), CSRF/Origin, signed media URLs; each item links a test.
- CI: `pip-audit`, `pnpm audit --audit-level high`, gitleaks, Trivy image scan on release builds.
- `SECURITY.md` with a private reporting address and response times.

### Endpoints and permissions added
| Method, path | Permission |
|---|---|
| GET `/api/ready` | public |
| GET `/api/admin/plugins` (loaded plugins, versions, licences, skipped with reason) | `workspace.manage` (owner) |

No new screens beyond an "Installed plugins" section in Settings for owners; solo makers who self-host
are owners and see it.

## Risks / Trade-offs

- [Matrix test brittle as routes grow] → minimal inputs come from per-route factories registered next to
  each router; missing factory fails with a clear message.
- [Benchmark lift is small or negative] → published either way (spec); method and raw data make it
  checkable; we do not tune on the test split.
- [Helm chart rots without users] → kind install + upgrade smoke test on every release tag.
- [SDK split breaks generation-core imports] → the move is mechanical; the app's existing provider tests
  must pass unchanged, and SDK and app versions are pinned together.
- [ffmpeg GPL build in the image] → Studio calls it as a separate program; notices record the build; an
  LGPL-only build is documented for those who need it.

## Migration Plan

1. Land code changes (headers, licence, notices, telemetry, SDK move, self-hosting) in the private repo.
2. Run the export script; review its scan report; create the public repo from the export.
3. Tag the first public release with images, chart and `UPGRADING.md` "first release" note.
Rollback: the public repo can be deleted before announcement; licence change has no data impact.

## Open Questions

- The GitHub organisation name and container registry path (placeholders `<org>` until chosen).
- Whether `craft/house-lessons.md` is cleared for publication or moves to the private craft pack.

## Implementation notes

Recorded by st-or1 while implementing; where these differ from the decisions above, these describe what
was built.

- **Private-material check (2.1, 2.2).** Verification uses `scripts/check_private.py` rather than a plain
  grep: it fails on VPN (CGNAT) addresses, VPN host names, private words, personal email domains, home
  folders, database files other than `library/library.sqlite`, media missing from `media-licences.yaml`, and
  text matching the private craft database. Private words and host names are stored only as SHA-256 hashes
  (`scripts/private-scan/terms.sha256`); the craft database is represented by sampled 8-word shingle hashes
  (`craft.fingerprints`, threshold 2 hits per file), so the check can run in public CI without publishing
  what it protects. A line marked `gitleaks:allow` is exempt (used for test fixtures). gitleaks runs with
  `.gitleaks.toml` (the default rules plus the VPN patterns).
- **Export.** `scripts/export-public.sh` makes the fresh-history tree from `git archive HEAD` minus
  `scripts/public-exclude.txt`, scans it and makes one signed-off commit. It never pushes. `craft/` is
  excluded until the owner clears `craft/house-lessons.md` (open question above).
- **Licences.** Besides the design's list, `notices.py` allows MIT-0, MIT-CMU, 0BSD, Zlib, Unlicense,
  BlueOak-1.0.0, PSF-2.0/Python-2.0, CC0-1.0 and "Apache-2.0 WITH LLVM-exception"; packages whose metadata
  names no SPDX licence carry a reviewed entry in its `RECORDED` table. Blender is GPL-3.0-or-later (the
  official build), run as a separate program in its own image.
- **Headers and DCO verification (1.2, 1.3).** The CI jobs were verified locally against temporary git
  repositories (a missing header and an unsigned commit fail with the file or commit named), not by opening
  a real pull request: nothing is pushed before the owner publishes.
- **Pack template (3.1).** `packs/_template/` is never installed (the loader skips `_` folders); its
  `pack.yaml` name is `template`, and the validator compares a pack's name with its folder name minus a
  leading underscore.
- **Plugin SDK (7.1).** The contract lives in `studio_plugin_sdk.contract`; the app's
  `studio.generation.providers.contract` re-exports it, so every existing import is unchanged. The SDK adds
  `RunContext.quote_id` (the runner passes the accepted quote) and the guide's names `GenerationRequest`,
  `Quote`, `JobStatus` as aliases. One existing test fixture changed: `tests/test_gen_providers.py`'s fake
  plugin now declares a manifest, because 7.2 skips plugins without one; its assertions are unchanged.
- **Manifests (7.2).** A plugin exposes `manifest` (a `PluginManifest` or a dict) on the object its entry
  point names. Built-in providers need none. The SDK range is a PEP 440 specifier (`>=1,<2`).
- **Conformance kit (7.3).** HTTP is answered from JSON cassettes (httpx transports patched), sockets and DNS
  are blocked, and the "quote before paid work" rule calls `generate()` without a quote for any case whose
  estimate is not free or whose cassette marks a paid call. Kit output is one pytest test per rule.
- **Template CI (7.4).** `scripts/check-plugin-template.sh IMAGE` copies and renames the template, runs its
  kit tests, installs it into the API image and reads the data behind `GET /api/admin/plugins` inside the
  container (the owner-only route itself is covered by `tests/test_plugin_sdk.py`). The template pins its
  vendor address in code and downloads outputs only from the vendor's HTTPS hosts, so a workspace setting
  cannot point the worker at internal addresses.
- **Installed plugins (7.5, st-lsweb).** Settings shows the section only with `workspace.manage`, below the
  workspace card: one row per provider from `GET /api/admin/plugins` (built-ins marked "built in" with the
  Studio licence; plugins with version, licence, capabilities, declared SDK range and model licences), loaded or
  skipped with the reason. The Playwright case installs `plugins/template-provider` and a fixture plugin
  (`apps/web/e2e/fixtures/plugins/studio-provider-oldsdk`, SDK `>=2,<3`) into the test API's environment with
  `uv pip install --no-deps`, as a self-hoster would, then restarts it. A skipped plugin whose manifest parses
  but fails a check (an SDK range this Studio doesn't ship) is listed with what it declared (licence, SDK range,
  capabilities): `ManifestProblem` carries the parsed manifest. Only a manifest that doesn't parse shows "—".

- **Observability (group 5).** `studio/telemetry/`: one setup for the API and workers. Exporters exist only
  when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (OTLP/HTTP); every span passes a scrubbing exporter that applies
  the deny list (`scrub.py`) to attributes, event attributes and the status description. SQLAlchemy is traced
  with `EngineTracer` on each engine (the instrumentor's `instrument()` needs greenlet). Job traces travel in
  `jobs.input["_trace"]` (W3C `traceparent`), which `JobContext.input` hides from handlers. `sentry-sdk` is
  pinned `<3`: 3.x is built on OpenTelemetry and installs its own tracer provider. The Compose observability
  stack is a separate file (`deploy/compose.observability.yaml`, otel-lgtm and GlitchTip), not a profile in
  `compose.yaml`: its required passwords (`${VAR:?}`) would otherwise break the base stack's `config`.
  Verified on the dev box for the API and workers (a request trace in Tempo; a forced job failure in Tempo
  and in GlitchTip with the same trace id). The web server's OpenTelemetry setup is web code, left to a web
  session, so 5.5 stays open.
- **Web server OpenTelemetry (5.5, st-llweb).** `apps/web/src/instrumentation.ts` loads the Node SDK
  (`src/lib/telemetry/node.ts`) only on the Node.js runtime and only when `OTEL_EXPORTER_OTLP_ENDPOINT` is
  set, with service name `studio-web`. Web traces only: no metrics, and no `SENTRY_DSN` on web (errors
  behind pages come from the API, which reports them). The http instrumentation forwards W3C `traceparent`
  on the proxied `/api` call, so the API's spans join the web trace; Next.js opens no server span for a
  rewritten request, so that client span is the trace root. Spans pass a TypeScript copy of the deny list
  (`src/lib/telemetry/scrub.ts`) before export. Compose (base and prod) and the Helm chart pass the endpoint
  to the web service. Verified on the dev box: a page trace and a one-trace `/api` call in Tempo, and none
  of a planted cookie, email, query token or share-path token in the stored traces.
- **Liveness and readiness (6.1).** `/api/health` is liveness only (`{"status":"ok"}` while the process
  answers). `/api/ready` checks the database (as `studio_app`), an object-store write/read/delete, and the
  schema against the code's Alembic heads. In production, `get_settings()` refuses to start naming every
  missing required setting (`studio/upgrade.yaml`, parsed with python-dotenv like Settings) and never falls
  back to the development secret; `create_app()` refuses to start when a reachable database is behind the
  code. An unreachable database at start is not fatal (readiness reports it).
- **Upgrades on Compose (6.2).** A bare `docker compose up -d` recreates the one-shot `migrate` service and
  stops the API that depends on it before the migration has run, so a failed migration would leave nothing
  serving (found by the failing-upgrade smoke test). The documented upgrade is `run --rm migrate` then
  `up -d`; `up` alone stays right for a first install. `deploy/scripts/smoke-compose.sh` checks install,
  upgrade across a new migration, and a failing migration that leaves the old API serving.
- **Helm (6.3).** The web image reaches the API at `http://api:8000` (set when the image is built), so the
  chart names the API Service `api`: one release per namespace. The migration Job is a `pre-install,
  pre-upgrade` hook (`post-install` with the bundled database, which the install creates); the API and
  workers wait for the schema in an init container (`python -m studio.ops.wait_schema`). Test releases with
  an extra and a failing migration are made by `deploy/scripts/make-upgrade-images.sh` and never published.
  `smoke-helm.sh` was run on kind on the dev box (install ready, sign-up 200, upgrade ran `9999_1` once,
  failing upgrade stopped with the old pods serving). The bundled CloudNativePG option is linted, not
  installed (it needs the operator).
- **Doctor and upgrade notes (6.4).** `python -m studio.doctor` is run from the new release's image against
  the current settings, so the new `upgrade.yaml` names settings the running release doesn't know. Each
  release's `notes` anchor must exist in `UPGRADING.md` (a test checks it).
- **Backups (6.5).** `backup.sh` dumps the database before copying media, so every file the dump refers to
  exists. `restore.sh` runs the migrations once on the empty database (creating the `studio_app` role with
  the new install's password, which `pg_dump` does not carry), restores with `--clean --single-transaction`,
  then migrates again for a backup from an older release. S3 media are left to the bucket's own versioning
  or replication; the script saves the database only in that case.
- **CI (6.2, 6.3, 6.5).** `.github/workflows/self-hosting.yml` runs the three smoke scripts from images it
  builds. Nothing is pushed or published, and the workflow has not run on GitHub (the repository is not
  published); the same scripts were run on the dev box. `ghcr.io/studio-org` is a placeholder image prefix
  for the owner to set when publishing.
- **Clean machine (6.6).** The dev box has no VM tooling and installing it would change the host, so the
  compose guide was followed in a fresh `docker:dind` container (its own empty Docker engine).
- **Benchmark register (8.1).** GenEval is pinned to `djghosh13/geneval@af4902f` (MIT; 553 prompts; scorer
  weights Mask2Former from mmdetection, Apache-2.0, and OpenAI CLIP ViT-L-14 through open_clip). The ArcFace
  cast-set entry records InsightFace 2.1 (code MIT) and that its pretrained recognition models (buffalo_l) are
  for non-commercial research only, with InsightFace asking for licensing contact since 2025-11-24. The cast set
  is not assembled yet and the entry has no harness adapter, so the CLI refuses to run it. The owner decides
  before any ArcFace run.
- **Paired runner (8.2).** The Studio arm's judge uses the evals judge feature (`evals.score`) on the live
  `keyframe-basics` rubric. A retry uses seed + k x 1,000,000, and the kept picture is the first that passes,
  else the best judged. The library has no prompt for object scenes: `keyframe.still` assumes a person (gaze,
  action), and GenEval items fill only `subject`. The runner refuses a Studio prompt whose variables an item
  cannot fill, so the GenEval run in 8.4 needs a fitting library prompt (or an adapter mapping the owner
  accepts) before it can start. Every adapter scores from one picture per arm per item; GenEval's paper uses
  four samples per prompt, and `method.md` states the count.
- **Results (8.3).** Interval: 95% paired percentile bootstrap over items (10,000 resamples, seed 0). The
  verdict is "Studio higher" or "Studio lower" only when the interval excludes zero. The docs page lists every
  run newest first, and a test checks the committed page matches the committed results. Pictures stay out of
  git (`bench/.gitignore`). CI runs `bench/tests` as a new `bench` job in `repo-hygiene.yml`.
- **Security pass (4.1–4.3, st-ea1).** `apps/api/studio/security/permission_map.py` maps every route
  (`"METHOD /api/path"`) to the permission its `require()` checks, or to `public`, `token` (a signed or
  invitation token in the path), `guest` (a review-link session), `self` (the caller's own account), `member`
  (any role in the workspace), `team` (any role but client) or `project` (anyone who can see the project).
  `tests/test_permission_matrix.py` fails on an unmapped route, naming it, and on an entry that disagrees with
  `require()`. The matrix calls each of the 383 routes as all seven roles and as the owner of another
  workspace. Its minimal inputs are built per route rather than by hand-written factories: path, query and
  body ids from rows the seed made, the smallest value each body schema accepts (an enum's last value, the
  weakest role); event streams are opened, their status read, and closed. Giving every role `content.edit`
  makes the matrix fail on 71 calls. A gate's named-approver refusal
  (`not_approver`) is a business rule, not a wrong 403.
  Rate limits are in `studio/security/ratelimit.py`: uploads, review-link sessions, guest comments and
  unknown link tokens. All but the last count database rows. The unknown-token limit is kept in each
  process's memory, because a miss leaves no row. Sign-in and API tokens kept their existing limits
  (`auth/routes.py`, `agent/guard.py`). The SSRF guard was already `studio/net/safe_fetch.py` on reference
  links; 4.2 adds a test on the route itself.
  CI: `.github/workflows/security.yml` runs `scripts/audit_deps.sh` (pip-audit on the exported uv lock, every
  severity, and `pnpm audit --audit-level high`), with a self-test that a `jinja2==2.10` pin fails, plus
  Trivy on api and web images it builds itself. Gitleaks stays in `repo-hygiene.yml`. Checklist:
  `docs/security/review-2026.md`.
- **Object-scene prompt and ArcFace drop (after 8.3, decided by the orchestrator for the owner).** New pack
  entries `model-templates/image-object-scene` (library prompt `image.object-scene` v1: style, subject, count,
  colour, position) and `composition-rubric/object-scene-basics` (objects and count critical; colour, position,
  nothing extra), both packs at 1.1.0, imported with `import-packs`. The eval set `object-scene` (12 scenes of
  our own across GenEval's six kinds, none a GenEval prompt; counting and position critical) is appended by
  `bench/object_scene.py`, whose `variables()` also fills the prompt for GenEval items, so GenEval now runs
  without `--studio-prompt`. Its baseline is a placeholder recorded on the mock provider and the fake judge
  (judge model `fake`); it must be re-recorded on real models within an approved quote before it means
  anything. The bench judge's label now carries the Studio prompt, so a rubric about counts and colours can be
  judged; the offline harness labels pictures only "case N", which the evals owner may want to change for
  such sets. The ArcFace entry is unchecked with a `dropped` note (non-commercial weights), so the CLI
  refuses it.
