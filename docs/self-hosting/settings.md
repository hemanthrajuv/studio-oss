<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Settings

Studio is configured only through environment variables: `deploy/.env.prod` with Compose, values plus one
Secret with Helm. **Required** settings are listed in `apps/api/studio/upgrade.yaml`; in production the API
and workers refuse to start while any is missing and name every missing one. `python -m studio.doctor`
checks a settings file against them (see [upgrades.md](upgrades.md)).

## Required

| Setting | What it is |
|---|---|
| `STUDIO_SECRET_KEY` | Signs sessions and encrypts the provider keys stored in the database. `openssl rand -hex 32`. Keep it: a restore needs the same value. |
| `STUDIO_DATABASE_URL` | Postgres URL of the owner role, `postgresql+psycopg://studio:<password>@<host>:5432/studio`. Compose builds it from `POSTGRES_PASSWORD`. |
| `STUDIO_APP_DB_PASSWORD` | Password the migrations give the `studio_app` role, which the API uses so row-level security applies. Or set `STUDIO_APP_DATABASE_URL` to a full URL for that role. |
| `STUDIO_APP_ORIGIN` | The address people open, e.g. `https://studio.example.org`. Requests from other origins are refused. Compose sets it from `STUDIO_PUBLIC_URL`. |
| `STUDIO_OBJECTS_BUCKET` | Only with `STUDIO_OBJECTS_BACKEND=s3`: the media bucket. |

## Media storage

| Setting | Default | |
|---|---|---|
| `STUDIO_OBJECTS_BACKEND` | `local` | `local` (a volume) or `s3` (any S3-compatible store) |
| `STUDIO_OBJECTS_ROOT` | `/srv/data/objects` in the image | where `local` keeps files |
| `STUDIO_OBJECTS_ENDPOINT`, `STUDIO_OBJECTS_REGION`, `STUDIO_OBJECTS_PREFIX` | empty | S3 endpoint (empty for AWS), region, key prefix |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | empty | S3 credentials (or the host's instance role) |
| `STUDIO_MAX_UPLOAD_BYTES` | 512 MiB | largest upload |
| `STUDIO_MEDIA_URL_SECONDS` | 3600 | how long a signed media link works |

## Language model, email

| Setting | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | key for the copilot and writing tools |
| `STUDIO_LLM_ADAPTER` | `auto` | `auto`, `anthropic`, or `fake` (placeholder answers, for trying Studio without a key) |
| `STUDIO_MAIL_BACKEND` | `console` | `console` (written to the logs) or `smtp` |
| `STUDIO_SMTP_URL` | empty | `smtp://user:password@host:587?starttls=1` or `smtps://...:465` |
| `STUDIO_MAIL_FROM` | `Studio <studio@localhost>` | sender of invitations and password resets |

## Sessions and jobs

| Setting | Default | |
|---|---|---|
| `STUDIO_SESSION_DAYS` | 30 | how long a sign-in lasts |
| `STUDIO_COOKIE_SECURE` | secure when the origin is https | force the cookie's Secure flag on or off |
| `STUDIO_JOB_LEASE_SECONDS` | 30 | a worker's lease on a job; a crashed worker's job is retried after it |

## Observability

`OTEL_EXPORTER_OTLP_ENDPOINT`, `SENTRY_DSN`, `STUDIO_LOG_FORMAT`, `STUDIO_LOG_LEVEL`: see
[observability.md](observability.md). Empty means nothing is sent anywhere.

## Compose only

| Setting | |
|---|---|
| `STUDIO_VERSION`, `STUDIO_IMAGE_PREFIX` | which images to run |
| `POSTGRES_PASSWORD` | the bundled Postgres's owner password |
| `STUDIO_PUBLIC_URL` | becomes `STUDIO_APP_ORIGIN` |
| `STUDIO_WEB_BIND`, `STUDIO_WEB_PORT` | where the web app listens (default `127.0.0.1:3480`) |
| `STUDIO_DOMAIN` | the name the bundled Caddy gets a certificate for |
