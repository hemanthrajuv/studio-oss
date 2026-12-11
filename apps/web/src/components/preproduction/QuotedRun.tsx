// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// A model-run button for pre-production (breakdown runs, card drafts) that shows its quote before the run
// and sends that quote as the cost ceiling, like the writing RunButton. The quote comes from the caller
// (breakdown: /writing/estimate?action=breakdown; cards: /cards/{key}/estimate). A 409/422 carrying a new
// estimate replaces the shown quote and waits for another press; the job then streams below the button.

import { useCallback, useEffect, useState } from "react";
import { Button, type ButtonVariant } from "@/components/Button";
import { JobProgress, type JobState } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { ApiError } from "@/lib/api/client";
import { estimateLabel, jobIdOf, type Estimate, type JobRef } from "@/lib/writing/api";

function estimateFrom(body: unknown): Estimate | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  const d = (b.detail && typeof b.detail === "object" ? b.detail : b) as Record<string, unknown>;
  const e = (d.estimate ?? d) as Record<string, unknown>;
  return typeof e.cost_usd === "number" ? (e as unknown as Estimate) : null;
}

export interface QuotedRunProps {
  label: string;
  quote: () => Promise<Estimate>;
  run: (maxCost: number) => Promise<JobRef>;
  onDone?: (state: JobState) => void;
  variant?: ButtonVariant;
  disabled?: boolean;
  /** change to re-ask for the quote (e.g. after the input changed) */
  quoteKey?: unknown;
}

export function QuotedRun({ label, quote, run, onDone, variant = "default", disabled, quoteKey }: QuotedRunProps) {
  const say = useToast();
  const [est, setEst] = useState<Estimate | null>(null);
  const [estErr, setEstErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);

  const ask = useCallback(async () => {
    try {
      setEst(await quote());
      setEstErr(null);
    } catch (e) {
      setEst(null);
      setEstErr(e instanceof Error ? e.message : "No estimate");
    }
  }, [quote]);

  useEffect(() => {
    void ask();
  }, [ask, quoteKey]);

  const go = async () => {
    if (!est) return;
    setBusy(true);
    try {
      setJobId(jobIdOf(await run(est.included ? 0 : est.cost_usd)));
    } catch (e) {
      const next = e instanceof ApiError && (e.status === 409 || e.status === 422) ? estimateFrom(e.body) : null;
      if (next) {
        setEst(next);
        say(`The estimate changed to ${estimateLabel(next)}. Press again to accept it.`, { bad: true });
      } else say(e instanceof Error ? e.message : "Could not start.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="run">
      <Button variant={variant} onClick={go} busy={busy} disabled={disabled || !est || !!jobId} title={estErr ?? undefined}>
        {label} · <span className="cost-inline">{estErr ? "no estimate" : estimateLabel(est)}</span>
      </Button>
      {estErr && !jobId && <p className="hint">{estErr}</p>}
      {jobId && (
        <div style={{ marginTop: 10 }}>
          <JobProgress
            key={jobId}
            jobId={jobId}
            title={label}
            onDone={(s) => {
              onDone?.(s);
              if (s === "failed") say(`${label} failed.`, { bad: true });
              void ask();
              setTimeout(() => setJobId(null), s === "succeeded" ? 800 : 6000);
            }}
          />
        </div>
      )}
    </div>
  );
}
