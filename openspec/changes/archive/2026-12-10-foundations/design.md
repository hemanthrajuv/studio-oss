# Design

## Context

The repo held a single-user prototype (now in `prototype/`): a stdlib HTTP server, film folders on disk, and
`claude -p` runs in threads. Its `storage/objects.py` adapter (local disk or S3-compatible) is good and is
reused. Nothing else is multi-user. See proposal.md for motivation. Specs in `specs/` define behaviour.

## Goals / Non-Goals

**Goals:** a layout every later change slots into without restructuring; tenant isolation that does not
depend on every query being written correctly; a job runner that later changes (writing, generation, render)
only plug handlers into.

**Non-Goals:** roles beyond "owner" and "member" (next change); OpenTelemetry stack; Helm; hosted billing.

## Decisions

### Repo layout
```
apps/api/            Python package `studio` (uv project)
  studio/main.py     FastAPI app factory
  studio/config.py   settings from env (.env at repo root)
  studio/db/         engine, session, tenant context, models/, Alembic migrations/
  studio/auth/       passwords, sessions, csrf, routes
  studio/tenancy/    companies, orgs, projects routes
  studio/jobs/       queue, worker, handlers registry, SSE route
  studio/media/      object store (ported from prototype), signing, routes
  studio/llm/        gateway + adapters: claude_cli, anthropic, fake
  studio/seed.py     demo data
  tests/
apps/web/            Next.js (App Router, TypeScript)
  src/lib/api/       generated types (openapi-typescript) + thin fetch client
  src/components/    design system ported from studio-design mock
  src/app/           routes: /signin, /signup, /, /p/[projectId]
deploy/compose.yaml  postgres, api, worker, web
packs/               content packs (empty until later changes)
```
*Alternative:* separate repos for api and web. Rejected: one PR per feature is simpler and the OpenAPI
client must change with the API.

### Same-origin API
Next.js rewrites `/api/*` to the FastAPI service. The browser only ever talks to one origin, so cookies
are first-party, CORS is not needed, and the Origin check is simple. *Alternative:* CORS with credentials;
rejected as more to get wrong.

### Tenant isolation with RLS
- Two database roles: `studio` (owner, runs migrations) and `studio_app` (no BYPASSRLS, used by the API and
  workers).
- Every tenant table has `company_id uuid not null` and a policy
  `USING (company_id = current_setting('app.company_id')::uuid)` with the same `WITH CHECK`.
- Each request opens a transaction and runs `SET LOCAL app.company_id = :id` for the active company before
  any tenant query. With no setting, `current_setting(..., true)` is null and no rows match.
- Tables needed before a company is known (`users`, `sessions`, `memberships` lookup) are not tenant tables
  and are only reached through auth code paths.
- Policies use plain equality on uuid, which is leakproof, so indexes on `company_id` stay usable.
*Alternative:* filter in app code only. Rejected: one missed filter leaks a client's film (S5).

### Tables (migration 0001)
| Table | Tenant | Purpose |
|---|---|---|
| `users` | no | id, email (citext unique), name, password_hash, created_at |
| `sessions` | no | id, user_id, token_hash (sha256), csrf_token, active_org_id, last_seen_at, expires_at |
| `login_attempts` | no | email, at (rate limiting) |
| `companies` | yes (own id) | id, name, created_by |
| `organisations` | yes | id, company_id, name |
| `memberships` | yes | company_id, org_id, user_id, role (`owner`, `member`) |
| `projects` | yes | id, company_id, org_id, title, kind, created_by, created_at |
| `assets` | yes | id, company_id, project_id, key, content_type, size, sha256, created_by |
| `jobs` | yes | id, company_id, project_id, kind, pool, state, input jsonb, result jsonb, error, attempts, max_attempts, run_after, lease_until, created_by, timestamps |
| `job_events` | yes | id, company_id, job_id, at, kind (progress, state, text), payload jsonb |
| `model_calls` | yes | id, company_id, project_id, job_id, feature, model, source, input_chars, output_chars, cost_usd, duration_ms, ok, error |

Membership lookup at sign-in uses a `SECURITY DEFINER` function `user_companies(user_id)` so the app role
can find which companies a user belongs to before a company is set.

### Auth
- argon2id hashes (argon2-cffi). Session token: 32 random bytes, stored as sha256; cookie `studio_session`,
  HttpOnly, SameSite=Lax, Secure when served over https, 30-day sliding expiry.
- CSRF: per-session token returned by `GET /api/auth/me`; the web client sends it as `X-CSRF-Token` on every
  unsafe method; middleware also rejects an Origin that is not the configured app origin.
- Rate limit: count `login_attempts` for the email in the last 15 minutes.

### Endpoints (all under `/api`)
| Method, path | Who |
|---|---|
| POST `/auth/signup`, `/auth/signin`, `/auth/signout`, `/auth/signout-all`; GET `/auth/me` | anyone / signed in |
| GET `/orgs`; POST `/orgs/{id}/activate` | member |
| GET, POST `/projects`; GET, PATCH `/projects/{id}` | member of the org |
| POST `/projects/{id}/assets` (multipart); GET `/projects/{id}/assets`; GET `/assets/{id}/url` | project member |
| GET `/media/{signed}` | anyone holding a valid signed URL |
| GET `/jobs/{id}`; POST `/jobs/{id}/cancel`; GET `/jobs/{id}/events` (SSE) | project member |
| GET `/health` | anyone |

Permissions in this change: a member of an organisation can do everything on its projects. Role checks come
in the people-and-roles change through a single `require(permission)` dependency introduced here as a stub.

### Job queue
- Claim: `UPDATE jobs SET state='running', lease_until=now()+interval, attempts=attempts+1 WHERE id = (SELECT id
  FROM jobs WHERE pool=:pool AND state='queued' AND run_after<=now() ORDER BY created_at FOR UPDATE SKIP
  LOCKED LIMIT 1) RETURNING *`. Workers renew the lease while running; a reaper requeues jobs whose lease
  expired.
- Workers run as the owner role for the claim only, then switch to `studio_app` with the job's company set
  for the handler's own queries. (The claim crosses tenants by design; handlers never do.)
- Handlers register by kind: `@handler("demo.echo", pool="llm")`. Each gets a context with
  `progress(msg)`, `text(chunk)`, `cancelled()`.
- Backoff: `run_after = now() + 2^attempts * 5s`, default `max_attempts=3`.
- SSE: the endpoint replays `job_events` after `Last-Event-ID`, then waits on Postgres `LISTEN job_<id>`
  (workers `NOTIFY` on each event), with a 2-second poll as fallback.
- Worker process: `python -m studio.worker --pools llm,gen,render`; compose runs one per pool.
*Alternative:* Redis/RQ or Celery. Rejected per scope: one less service to run.

### Media
- Reuse the prototype `ObjectStore` (local, s3). Keys: `{company_id}/{project_id}/{asset_id}`.
- Signed URL: `/api/media/{asset_id}.{expires}.{hmac}` with HMAC-SHA256 over id and expiry using
  `STUDIO_SECRET_KEY`, 1-hour lifetime. For S3 backends the endpoint redirects to a presigned S3 URL.
- Upload checks: size limit (default 512 MB), type sniffed from bytes (python-magic-free signature check for
  png, jpeg, webp, gif, mp4, mov, webm, wav, mp3, flac, pdf, plain text, json).

### Model gateway
- `llm.complete(feature, system, prompt, model, schema=None, stream=None, project_id=None, job=None)`.
- Adapters: `claude_cli` (ported flags from the prototype engine: stream-json, no tools, neutral cwd,
  `--json-schema` for structured output), `anthropic` (when `ANTHROPIC_API_KEY` is set), `fake` (deterministic
  canned replies keyed by feature; forced when `STUDIO_ENV=test`).
- Every call writes a `model_calls` row.

### Web app and design system
- Tokens copied from `studio-design/mock/web/styles.css` `:root` (light and dark, three font stacks:
  Newsreader, IBM Plex Sans Condensed, Courier Prime via `next/font`).
- Components: AppShell (sidebar + topbar), Button, Input, Field, Card, Badge, Tabs, Dialog, Toast, EmptyState,
  JobProgress (SSE). A `/dev/components` page lists them.
- Screens in this change: sign up, sign in, workspace home (project list + "New project"), project page
  placeholder showing title and assets upload.
- Typed client: `pnpm gen:api` runs `openapi-typescript` against `/api/openapi.json`; CI fails if the
  generated file is stale.

### Local run
`deploy/compose.yaml` runs postgres, api (runs `alembic upgrade head` on start), worker, web. For daily
development the API and web run on the Mac against the dev-box Postgres; `make dev` documents both.
`python -m studio.seed` creates `demo@studio.local` / a printed password and a sample project with a
generated placeholder image (no film stills).

## Risks / Trade-offs

- [RLS misconfigured so the app role bypasses it] → a test connects as `studio_app`, sets company A and
  asserts zero rows from B for every tenant table; another asserts the app role has no BYPASSRLS.
- [Forgetting `SET LOCAL` returns nothing, which looks like a bug] → the session dependency always sets it;
  a test hits each endpoint group as a second tenant.
- [`claude -p` is not available inside the API container] → compose passes `ANTHROPIC_API_KEY` if set;
  otherwise the LLM worker runs on the host (`make worker-llm`). Documented.
- [SSE through the Next.js rewrite may buffer] → set `X-Accel-Buffering: no` and test the stream through
  the web origin in Playwright.
- [Dev DB over an SSH tunnel drops] → tests fail fast with a clear "database unreachable" message.

## Migration Plan

New service; no data to migrate. The prototype keeps running from `prototype/` for reference. Rollback is
reverting the change's commits.

## Implementation notes

### Web and local run (web session)
- `/api/*` rewrites are resolved when Next.js builds, so `STUDIO_API_URL` is a build argument of the web
  image (`http://api:8000` in compose) as well as a run-time variable for `next dev`.
- `output: "standalone"` is switched on only for the Docker build (`STUDIO_WEB_STANDALONE=1`); local runs
  use `next start`. `compress: false` keeps SSE unbuffered through the Next proxy (verified in Playwright
  through the web origin, both locally and in compose).
- `apps/web` pins `packageManager: pnpm@10.12.1` so corepack resolves a working pnpm.
- Signed-in pages check the session client-side (`GET /api/auth/me`, redirect to `/signin?next=` on 401);
  `next` only accepts same-site relative paths.
- `/dev/components` shows JobProgress against a canned stream at `/dev/demo-job` (a web route, not the API),
  so the component page needs no backend.
- The API image keeps the code at `/srv/apps/api` because `studio.config` finds the repo root as
  `parents[3]` of `config.py`; no `.env` is baked in.
  It is built from the repo root (`-f apps/api/Dockerfile .`) so repo-root `packs/` lands at `/srv/packs`,
  which the API checks on start-up since the development-stages change.
- Compose runs one worker service per pool (`worker-llm`, `worker-gen`, `worker-render`) from the API
  image, and publishes only the web app on `127.0.0.1:${STUDIO_WEB_PORT:-3480}`. `STUDIO_PUBLIC_URL` sets
  the API's allowed Origin. The seed command (written by the api session) runs with
  `docker compose ... exec api python -m studio.seed`.
- The compose `worker-llm` has no `claude` CLI; it serves demo jobs and, with `ANTHROPIC_API_KEY`, the
  anthropic adapter. Otherwise run `make worker-llm` on a host where `claude` is signed in.

### API (api session)
- **Schema additions.** `sessions.active_company_id` stores the workspace a session is working in, next to
  `active_org_id`. `assets.filename` keeps the uploaded name for display and the download name.
- **Two SECURITY DEFINER functions.** `user_companies(uid)` lists the companies a user belongs to, which the
  app role cannot see through RLS before a company is set. `asset_for_media(aid)` is the lookup for a signed
  media URL: the HMAC is the authorisation there, so no session or company is set.
- **Live job events.** An insert trigger on `job_events` runs `pg_notify('job_<hex id>', event_id)`. SSE
  replays events after `Last-Event-ID` or `?after=`, then waits on LISTEN with a 2 s poll fallback. Each loop
  reads the job state before the events, so the final state event is never missed. Payloads: progress
  `{"message"}`, text `{"chunk"}`, state `{"state", "error"?, "result"?, "retry_in"?}`.
- **Job routes.** `POST /api/projects/{id}/jobs` only accepts kinds registered with `api=True`; their input
  is validated by the handler's pydantic model. The demo kinds are `demo.echo`, `demo.flaky`, `demo.sleep` and
  `demo.write` (which streams a model reply through the gateway). A job with no project is visible only to
  the person who created it.
- **CSRF.** Signup and signin need no CSRF token (there is no session yet), but they still pass the Origin
  check. An Origin that equals the request's own `scheme://host` is allowed, so the same-origin proxy
  through the web app works without listing it.
- **Body limit.** A pure ASGI middleware refuses a declared `Content-Length` over the upload limit + 1 MB
  with 413 before the body is read. The upload route also counts the bytes as it streams them.
- **Downgrade keeps the role.** `studio_app` is cluster-wide and shared by `studio` and `studio_test`, so
  the downgrade revokes its grants and drops the tables but never drops the role. The upgrade creates the
  role only if it is missing, then sets its attributes and password.
- **Health and seed.** `/api/health` (database + object store, 503 naming what failed) and
  `python -m studio.seed` (idempotent demo account, sample project, placeholder image) were written on the
  api side for tasks 8.1 and 8.2.
- **Model gateway.** `studio.llm.gateway.complete()` writes a `model_calls` row in its own transaction for
  every call, including failed ones and ones stopped by a cancelled job. Structured output is checked with
  jsonschema after the adapter returns, so every source gets the same check. The claude_cli adapter reads
  the cost from the CLI's `result` event. The anthropic adapter uses `messages.stream` and
  `output_config.format` (json_schema), computes cost from token usage for known models (unknown models
  record no cost), and turns `refusal` and `max_tokens` stop reasons into clear errors. `STUDIO_ENV=test`
  forces the fake adapter, and `get_adapter()` refuses any other source in tests.
- **Test databases.** Several sessions share the checkout, and two pytest runs rebuilding `studio_test` at
  once deadlock in DROP TABLE. Point `STUDIO_TEST_DATABASE_URL` at a database of your own (the api session
  verified on `studio_test_api`) when running tests in parallel with other work.
