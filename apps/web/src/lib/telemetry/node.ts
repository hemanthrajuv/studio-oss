// SPDX-License-Identifier: AGPL-3.0-or-later
// OpenTelemetry for the web server (open-source-release 5.5), loaded by src/instrumentation.ts only on the Node.js
// runtime and only when an OTLP endpoint is configured; with none set nothing is started and nothing is sent.
//
// Next.js traces its own work (a root span per request, rendering, route handlers, fetch). The http instrumentation
// adds client spans for outgoing calls, including the /api rewrite proxied to the API, and injects the W3C
// `traceparent` header, so the API's spans join the web request's trace. Incoming requests are left to Next.js's own
// root span (which reads any incoming traceparent). Every span passes the deny list before export (./scrub).
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { HttpInstrumentation } from "@opentelemetry/instrumentation-http";
import { NodeSDK } from "@opentelemetry/sdk-node";
import { cleanAttributes, cleanSpanName, cleanText } from "./scrub";

type Exported = Parameters<OTLPTraceExporter["export"]>;
type Span = Exported[0][number];

/** A copy of a finished span with its name, attributes, events and status cleaned; the original is untouched. */
function scrubbed(s: Span): Span {
  return {
    name: cleanSpanName(s.name),
    kind: s.kind,
    spanContext: () => s.spanContext(),
    parentSpanContext: s.parentSpanContext,
    startTime: s.startTime,
    endTime: s.endTime,
    status: s.status.message ? { ...s.status, message: cleanText(s.status.message) } : s.status,
    attributes: cleanAttributes(s.attributes),
    links: s.links.map((l) => ({ ...l, attributes: cleanAttributes(l.attributes) })),
    events: s.events.map((e) => ({ ...e, attributes: cleanAttributes(e.attributes) })),
    duration: s.duration,
    ended: s.ended,
    resource: s.resource,
    instrumentationScope: s.instrumentationScope,
    droppedAttributesCount: s.droppedAttributesCount,
    droppedEventsCount: s.droppedEventsCount,
    droppedLinksCount: s.droppedLinksCount,
  } as Span;
}

class ScrubbingExporter {
  constructor(private readonly inner: OTLPTraceExporter) {}
  export(spans: Exported[0], done: Exported[1]) {
    this.inner.export(spans.map(scrubbed), done);
  }
  shutdown() {
    return this.inner.shutdown();
  }
  forceFlush() {
    return this.inner.forceFlush();
  }
}

const sdk = new NodeSDK({
  serviceName: process.env.OTEL_SERVICE_NAME || "studio-web",
  // endpoint, headers and timeouts come from the standard OTEL_EXPORTER_OTLP_* variables
  traceExporter: new ScrubbingExporter(new OTLPTraceExporter()),
  instrumentations: [
    new HttpInstrumentation({
      disableIncomingRequestInstrumentation: true,
      // no request or response headers are recorded (the default); only the trace context travels
    }),
  ],
});
sdk.start();
process.once("SIGTERM", () => void sdk.shutdown().catch(() => undefined));
