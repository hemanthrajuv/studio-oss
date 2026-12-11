// SPDX-License-Identifier: AGPL-3.0-or-later
// A canned server-sent event stream so /dev/components can show JobProgress without the API.
export const dynamic = "force-dynamic";

const steps: [string, Record<string, unknown>][] = [
  ["state", { state: "running" }],
  ["progress", { message: "Reading the premise" }],
  ["progress", { message: "Drafting three loglines" }],
  ["text", { chunk: "A widow counts the tags on the rescue board." }],
  ["state", { state: "succeeded" }],
];

export async function GET() {
  const enc = new TextEncoder();
  const stream = new ReadableStream({
    async start(controller) {
      for (const [i, [kind, payload]] of steps.entries()) {
        controller.enqueue(enc.encode(`id: ${i + 1}\nevent: ${kind}\ndata: ${JSON.stringify(payload)}\n\n`));
        await new Promise((r) => setTimeout(r, 250));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no" },
  });
}
