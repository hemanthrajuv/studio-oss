// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// agent-security 2.4: the "instructions were ignored" warning on a job's result. The gateway wraps project
// text (scripts, notes, web pages) in untrusted blocks; when the model reports instructions inside them, the job
// gets a `warning` event {code: "untrusted_instructions", message, seen} and its result carries the same
// payload in `warnings`. Shown live by JobProgress and afterwards on the result (a critique reads its job).

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";

export const UNTRUSTED = "untrusted_instructions";

export interface JobWarning {
  code?: string;
  message?: string;
  seen?: string[];
}

export const ignoredOf = (ws: unknown): JobWarning[] =>
  Array.isArray(ws) ? (ws as JobWarning[]).filter((w) => w && typeof w === "object" && w.code === UNTRUSTED) : [];

/** The warning for a list of job warnings, or (given `jobId`) for the job's stored result. */
export function InstructionsIgnored({ warnings, jobId }: { warnings?: JobWarning[]; jobId?: string | null }) {
  const [loaded, setLoaded] = useState<JobWarning[]>([]);
  useEffect(() => {
    if (!jobId || warnings) return;
    let gone = false;
    api
      .get<{ result?: { warnings?: unknown } | null }>(`/jobs/${encodeURIComponent(jobId)}`)
      .then((j) => !gone && setLoaded(ignoredOf(j.result?.warnings)))
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [jobId, warnings]);
  const ws = warnings ? ignoredOf(warnings) : loaded;
  if (!ws.length) return null;
  const seen = Array.from(new Set(ws.flatMap((w) => w.seen ?? [])));
  return (
    <div role="status" className="small" data-testid="instructions-ignored" style={{ margin: "8px 0" }}>
      <span className="pill flag">Instructions ignored</span> {ws[0].message || "This text contained instructions, which were ignored."}
      {seen.length > 0 && (
        <details>
          <summary className="muted">What the model saw</summary>
          <ul>
            {seen.map((s, i) => (
              <li key={i}>
                <q>{s}</q>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
