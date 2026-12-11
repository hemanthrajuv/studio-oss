// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { Badge } from "@/components/Badge";
import { variantName, type VariantRun } from "@/lib/api/evals";
import { enc, usd } from "@/lib/api/learning";

const STOPPED: Record<string, string> = {
  budget: "Stopped at the approved budget; the results so far are kept.",
};

/** A variant or monitor run (evals-and-arena 3.1): every variant side by side, best mean first. */
export function VariantRunCard({ r, children }: { r: VariantRun; children?: React.ReactNode }) {
  const best = Math.max(...r.variants.map((v) => v.mean ?? -1));
  return (
    <div className="card pad" data-testid="variant-run" data-run={r.id} data-status={r.status} data-mode={r.mode} style={{ marginBottom: 18 }}>
      <div className="ll-runhead">
        <span>
          <b>run-{r.id.slice(0, 6)}</b> · <Link href={`/prompts/${enc(r.prompt_key)}`}>{r.prompt_key}</Link>{" "}
          <span className="small muted">
            · {r.mode === "monitor" ? "monitor run" : `${r.variants.length} variants`} · {r.cases} case{r.cases === 1 ? "" : "s"}
          </span>
        </span>
        <Badge tone={r.status === "failed" ? "bad" : r.status === "stopped" ? "flag" : r.status === "done" ? "stamp" : "neutral"}>{r.status}</Badge>
      </div>
      <div className="ll-bars" data-testid="variant-bars">
        {r.variants.map((v) => (
          <div className="b" key={v.key} data-variant={v.key} style={{ gridTemplateColumns: "minmax(0, 1.3fr) 1fr 150px" }}>
            <span>
              {variantName(v)}
              {v.live && <span className="small muted"> · live</span>}
            </span>
            <span className={`m${v.mean != null && v.mean === best ? " new" : ""}`} title={`mean ${v.mean ?? "—"}`}>
              <i style={{ width: `${Math.round((v.mean ?? 0) * 100)}%` }} />
            </span>
            <span className="small">
              <b>{v.mean == null ? "—" : v.mean.toFixed(2)}</b> · {v.passed}/{v.scored} passed · {usd(v.cost_usd)}
              {v.seconds_per_output != null && ` · ${v.seconds_per_output.toFixed(1)}s each`}
            </span>
          </div>
        ))}
        <p className="small muted">Blue: the best mean so far. Scores are the AI judge’s, 0 to 1.</p>
      </div>
      {r.stopped_reason && (
        <p className="hint small" data-testid="run-stopped">
          {STOPPED[r.stopped_reason] ?? `Stopped: ${r.stopped_reason}.`}
        </p>
      )}
      <p className="small">
        Spent {usd(r.cost_usd)}
        {r.trace_id && (
          <>
            {" "}
            · <Link href={`/traces/${r.trace_id}`}>Open the trace</Link>
          </>
        )}
      </p>
      {children}
    </div>
  );
}
