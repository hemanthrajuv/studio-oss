// SPDX-License-Identifier: AGPL-3.0-or-later
// Next.js calls register() once when the server starts. Telemetry is off unless an OTLP endpoint is configured
// (the same switch as the API and workers: docs/self-hosting/observability.md); the SDK is Node.js only.
export async function register() {
  const configured = process.env.OTEL_EXPORTER_OTLP_ENDPOINT || process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT;
  if (process.env.NEXT_RUNTIME === "nodejs" && configured) {
    await import("./lib/telemetry/node");
  }
}
