# Proposal

## Why

Every Studio feature (scripts, shots, generation, review, copilot) needs the same ground to stand on:
accounts, tenant isolation, a job runner that survives restarts, media storage, model calls and a web shell.
The prototype has none of these as a multi-user service, so this change builds them once, on the chosen
stack, before any feature work starts.

## What Changes

- A monorepo: `apps/api` (FastAPI service and worker), `apps/web` (Next.js), `packs/`, `deploy/`.
- Accounts: sign up, sign in, sign out, sign out everywhere, with server-side sessions and CSRF protection.
- Tenancy: company → organisation → project, with every tenant row isolated by the database itself.
  A new sign-up lands in a personal workspace of one with no setup screens (S1).
- A durable job queue with worker pools and live progress in the browser.
- Object storage wired into the API (local disk or S3-compatible), with short-lived signed media URLs (O1).
- A model-call adapter that the rest of the app uses for every LLM call (CLI, API key, or fake for tests).
- One-command local run with sample data and no private media (S8).
- The web app shell and a component library ported from the approved design mock.
- The prototype moves to `prototype/` as reference only. **BREAKING** for anyone running `server/serve.py`.

Use cases delivered: S1, S5, S8, O1 (and plan items FND-1 to FND-9).

Out of scope: roles and invitations (people-and-roles change), any film stage, generation providers,
observability stack (FND-10, later), Helm and hosted deployment.

## Capabilities

### New Capabilities
- `accounts`: sign-up, sign-in, sessions, sign-out, and the personal workspace created on sign-up.
- `tenancy`: companies, organisations and projects, and the guarantee that one tenant's data is never
  readable or writable by another.
- `jobs`: durable background jobs with retries, cancellation and live progress.
- `media-storage`: storing and serving media through signed, expiring URLs.
- `model-gateway`: one way for every feature to call a language model, with recorded cost and time.
- `local-run`: running the whole app with one command and sample data.

### Modified Capabilities
(none, there are no existing specs)

## Impact

- New code: `apps/api`, `apps/web`, `deploy/compose.yaml`, `packs/` (empty placeholder).
- Moved: prototype server, web and config into `prototype/`.
- Dependencies: FastAPI, SQLAlchemy 2, Alembic, psycopg 3, argon2-cffi, sse-starlette, boto3 (optional),
  Next.js, React, openapi-typescript, Playwright.
- Infrastructure: Postgres 17 (dev instance on the dev box, port 55440 via SSH tunnel).
