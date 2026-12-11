<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Observability

Studio sends nothing anywhere unless you configure it. Three independent switches:

| Setting | What it turns on |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OpenTelemetry traces and metrics over OTLP/HTTP, from the API and every worker; traces from the web server |
| `SENTRY_DSN` | error reports over the Sentry protocol, to GlitchTip (self-hosted) or Sentry |
| `STUDIO_LOG_FORMAT` | `json` (default in production) or `console`; logs always go to stderr |

Standard OpenTelemetry variables also apply (`OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_HEADERS`,
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, `OTEL_TRACES_SAMPLER`, ...). `STUDIO_LOG_LEVEL` sets the log level.

## What you get

- **Traces.** Every API request (FastAPI), database call (SQLAlchemy, psycopg) and outgoing HTTP call
  (httpx). Background jobs join the trace of the request that queued them: a job attempt is a span
  `job <kind>` with the job id, kind, pool, attempt and outcome, so a failed render shows under the click
  that started it. Health and readiness checks are not traced.
- **Metrics.** `studio.jobs.finished` and `studio.jobs.duration` by job kind, pool and outcome;
  `studio.queue.depth` and `studio.queue.oldest_wait` by pool and kind, reported by the workers.
- **Logs.** One JSON object per line with `trace_id`, `span_id`, and `request_id` (API; also returned as
  the `X-Request-ID` header) or `job_id` (workers).
- **Error reports.** Unhandled API errors and failed job attempts, with the release (`studio@<version>`),
  the environment and the trace id as the `trace_id` tag, so you can jump from an error to its trace.

## What never leaves the process

One deny list (`apps/api/studio/telemetry/scrub.py`) covers spans, log lines and error reports:

- values of anything named like a password, token, secret, cookie, authorization, API key, session, CSRF
  token, email or DSN are replaced with `[redacted]`;
- request and response headers are not recorded on spans; error reports keep only `User-Agent`,
  `Content-Type`, `Content-Length`, `Accept`, `Host` and `X-Request-ID`;
- request bodies, cookies, query strings and user details are dropped from error reports;
- URLs lose their query string and any token-like path segment (invitation, share and reset links);
- any text is cleaned of bearer tokens, Studio API tokens (`stu_...`), `sk-...` keys, email addresses and
  every provider secret Studio has decrypted.

Error reports carry no local variables. Performance tracing and profiling are never sent to Sentry:
traces go through OpenTelemetry only.

## A local stack with Docker Compose

`deploy/compose.observability.yaml` adds, under the `observability` profile:

- `otel-lgtm` (Grafana with Tempo for traces, Prometheus for metrics and Loki for logs, behind one OTLP
  endpoint), Grafana on `http://localhost:3481`;
- `glitchtip` with its own Postgres and Valkey, on `http://localhost:3482`.

Both are published on loopback only.

1. Add to `deploy/.env` (generate each with `openssl rand -hex 32`):

   ```
   GRAFANA_ADMIN_PASSWORD=...
   GLITCHTIP_DB_PASSWORD=...
   GLITCHTIP_SECRET_KEY=...
   ```

2. Start everything:

   ```bash
   docker compose -f deploy/compose.yaml -f deploy/compose.observability.yaml --env-file deploy/.env \
     --profile observability up -d --build
   ```

3. Open GlitchTip at `http://localhost:3482`, sign up, create an organisation and a Python project, and
   copy its DSN. Then set `ENABLE_USER_REGISTRATION: "false"` for the `glitchtip` service if others can
   reach the machine.

4. Add to `deploy/.env`, replacing the DSN's host with the service name so the containers can reach it:

   ```
   OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-lgtm:4318
   SENTRY_DSN=http://<key>@glitchtip:8000/<project id>
   ```

   and run the command from step 2 again, so the API and workers restart with them.

5. Check it works:
   - Sign in to Studio. In Grafana (`admin` and your password) open **Explore → Tempo** and search for
     service `studio-api`: the `POST /api/auth/signin` trace is there, with its database spans.
   - Start anything that runs a background job; its `job <kind>` span appears inside the same trace.
   - Force an error: a job that fails (for example a render whose input file is missing) appears in
     GlitchTip under **Issues**, with the `trace_id` tag. Search that id in Tempo to see the trace.

To send to a hosted service instead, set `OTEL_EXPORTER_OTLP_ENDPOINT` (and `OTEL_EXPORTER_OTLP_HEADERS`
for its API key) and `SENTRY_DSN` to what it gives you; no profile is needed.

## The web server

The web server (Next.js) is traced too, behind the same `OTEL_EXPORTER_OTLP_ENDPOINT`: when it is empty
the OpenTelemetry SDK is not even loaded. The Compose files and the Helm chart pass the endpoint to the
`web` service with `OTEL_SERVICE_NAME=studio-web`. Traces only: the web server sends no metrics, and no
error reports (it renders pages; errors behind them come from the API, which reports them).

- **Pages.** Each page request is a server span named for its route (`GET /signin`), with Next.js's own
  spans for rendering beneath it.
- **`/api` calls.** The web server proxies `/api/*` to the API. Each proxied call is a client span
  (`GET`, with `url.full` such as `http://api:8000/api/auth/me`) that passes a W3C `traceparent` header,
  so the API's request and database spans appear under it in the same trace. Next.js does not open a
  server span of its own for a rewritten request, so this client span is the root of the trace.

The same deny list applies, in `apps/web/src/lib/telemetry/scrub.ts`: no request or response headers
(so no cookies) are recorded, URLs and span names lose their query string and token-like path segments
(a share link is recorded as `/share/[redacted]`), and text is cleaned of tokens, keys and email
addresses.

## Kubernetes

The Helm chart passes `observability.otlpEndpoint` and `observability.logFormat` to the API and every
worker (and the endpoint to the web server), and the optional `sentry-dsn` key of your `existingSecret`
as `SENTRY_DSN` (see [helm.md](helm.md)).
Point `observability.otlpEndpoint` at your OpenTelemetry Collector.

## Verified

On 2026-12-11 this setup was run on a Docker host with grafana/otel-lgtm 0.42.0 and GlitchTip 7.0.1: a
sign-up request appeared in Tempo as `POST /api/auth/signup` under service `studio-api`, a forced job
failure appeared in GlitchTip with release `studio@0.1.0` and the job's trace id, and that trace showed the
`job demo.flaky` span with its database spans.

The web server was checked the same way on 2026-12-11, with the stack above built from the working tree:
a page request appeared in Tempo under service `studio-web` as `GET /signin`, a request to
`/api/auth/me` through the web server was one trace holding the web client span and the API's
`GET /api/auth/me` span with its database spans, and a request carrying a session cookie, an email and a
token in the query string, and a share-style token in the path, left none of them in the stored traces.
The steps, through Grafana's HTTP API (`-u admin:$GRAFANA_ADMIN_PASSWORD`, port 3481 by default):

1. `GET /api/datasources/proxy/uid/tempo/api/search?q={resource.service.name="studio-web" && kind=server}`
   lists the web server's traces.
2. `GET /api/datasources/proxy/uid/tempo/api/traces/<trace id>` returns a trace; its batches show each
   span's `service.name`.
