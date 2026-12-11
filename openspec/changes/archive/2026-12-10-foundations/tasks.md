# Tasks

## 1. Scaffold

- [x] 1.1 Create `apps/api` uv project (package `studio`, Python 3.12) with FastAPI, SQLAlchemy 2, Alembic, psycopg 3, argon2-cffi, sse-starlette, pydantic-settings, pytest, httpx; verify `uv run pytest` runs (zero tests) and `uv run python -c "import studio"` succeeds
- [x] 1.2 Create `apps/web` Next.js (App Router, TypeScript, pnpm) with a `/api/*` rewrite to the API URL from env; verify `pnpm build` succeeds
- [x] 1.3 Add root `Makefile` (`dev-api`, `dev-web`, `worker`, `test`, `gen-api`, `seed`), root `.gitignore` additions and `packs/README.md`; verify `make test` runs the API suite

## 2. Database and tenancy

- [x] 2.1 Config (`studio.config`) reading `.env`; engine and session factory; owner and app connection URLs; verify a test connects to the test database or fails with "database unreachable"
- [x] 2.2 Alembic setup and migration 0001: roles `studio_app`, tables from design, RLS policies and grants, `user_companies()` function; verify `alembic upgrade head` then `downgrade base` both succeed on the test database
- [x] 2.3 Request dependency that opens a transaction as `studio_app` and runs `SET LOCAL app.company_id`; verify an isolation test: company A context sees zero rows of B in every tenant table, cross-tenant insert is rejected, and the app role has no BYPASSRLS
- [x] 2.4 Companies, organisations, projects routes (`/orgs`, `/orgs/{id}/activate`, `/projects` CRUD) with a `require(permission)` stub; verify pytest covers listing, create, switch org, and 404 for another tenant's project

## 3. Accounts

- [x] 3.1 Password hashing, session create/lookup/expiry, sign-up creating company + org + owner membership; verify tests for new account, duplicate email (any case), weak password, personal workspace created
- [x] 3.2 Sign-in with generic failure message and 10-per-15-minutes limit, sign-out and sign-out-all, `/auth/me` returning user, orgs and CSRF token; verify tests for each scenario in `specs/accounts`
- [x] 3.3 CSRF and Origin middleware for unsafe methods; verify tests: missing token → 403, foreign Origin → 403, valid request passes

## 4. Media storage

- [x] 4.1 Port `ObjectStore` (local, s3) from `prototype/server/storage/objects.py` into `studio.media` and its contract tests; verify tests pass for the local backend
- [x] 4.2 Upload route with size limit and byte-signature type check, `assets` rows, signed URL issue and `/media/{signed}` serving (redirect to presigned URL for s3); verify tests: upload png, refuse exe/oversize/html-named-png, expired and altered URL → 403, non-member → 404

## 5. Jobs

- [x] 5.1 Queue: enqueue, claim with SKIP LOCKED, lease renewal, reaper, retries with backoff, cancel; handler registry with `demo.echo` and `demo.flaky`; verify tests for success, retry-then-success, permanent failure, cancel queued, lease-expiry requeue, and pool separation
- [x] 5.2 Worker process `python -m studio.worker --pools ...`; verify a test starts a worker in-process and a queued job completes
- [x] 5.3 Job routes and SSE stream (replay after Last-Event-ID, LISTEN/NOTIFY with poll fallback); verify a test reads progress events and the final state from the stream, and another tenant gets 404

## 6. Model gateway

- [x] 6.1 Gateway API, `fake` adapter, `model_calls` recording, and forced fake in test env; verify tests for text, schema output, failure record
- [x] 6.2 `claude_cli` adapter (ported flags from `prototype/server/engine.py`, streaming into job text events) and `anthropic` adapter selected when a key is set; verify unit tests for command construction and stream parsing using recorded sample output (no real call)

## 7. Web app

- [x] 7.1 Port design tokens and fonts from `studio-design/mock/web/styles.css`; build AppShell, Button, Input, Field, Card, Badge, Tabs, Dialog, Toast, EmptyState, JobProgress; `/dev/components` page; verify `pnpm build` and a Playwright check that the page renders every component
- [x] 7.2 OpenAPI type generation (`pnpm gen:api`) and fetch client that sends cookies and the CSRF header; verify the generated file matches the running API
- [x] 7.3 Sign-up, sign-in, sign-out screens and workspace home (project list, new project dialog, org switcher only when more than one org); verify Playwright: sign up → land in workspace → create project → sign out → sign in again
- [x] 7.4 Project page placeholder with asset upload and image preview through signed URL, and a demo job button showing live JobProgress; verify Playwright uploads an image and sees it, and sees streamed job progress through the web origin

## 8. Local run

- [x] 8.1 Dockerfiles for api and web; `deploy/compose.yaml` with postgres, api (migrates on start), worker, web; `/api/health`; verify `docker compose up` on the dev box serves the app and health reports ok
- [x] 8.2 Seed command (idempotent demo account + sample project with a generated placeholder image); verify running it twice leaves one demo account
- [x] 8.3 Update `README.md` and `docs/technical.md` for the new layout (prototype moved, how to run, env vars); verify every documented command runs as written

## Workflow follow-up

- Archive the change after verification.
