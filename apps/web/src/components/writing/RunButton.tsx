// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// A model-run button that always shows its quote first ("Critique · about $0.09", or "included") and sends
// that quote as the run's cost ceiling (max_cost_usd). If the estimate rose meanwhile the API answers 409
// with the new estimate; the button shows it and waits for another press. The job then streams below.

import { useCallback, useEffect, useState } from "react";
import { Button, type ButtonVariant } from "@/components/Button";
import { JobProgress, type JobState } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { ApiError } from "@/lib/api/client";
import { estimateLabel, jobIdOf, type Estimate, type JobRef } from "@/lib/writing/api";
import { useWriting } from "./WritingShell";

export interface RunButtonProps {
  /** estimate action, as the API names it */
  action: "premise" | "loglines" | "script_draft" | "script_revise" | "critique";
  versionId?: string;
  label: string;
  run: (maxCost: number) => Promise<JobRef>;
  onDone?: (state: JobState) => void;
  variant?: ButtonVariant;
  disabled?: boolean;
  title?: string;
}

function estimateFrom(body: unknown): Estimate | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  const d = (b.detail && typeof b.detail === "object" ? b.detail : b) as Record<string, unknown>;
  const e = (d.estimate ?? d) as Record<string, unknown>;
  return typeof e.cost_usd === "number" ? (e as unknown as Estimate) : null;
}

export function RunButton({ action, versionId, label, run, onDone, variant = "default", disabled, title }: RunButtonProps) {
  const { w } = useWriting();
  const say = useToast();
  const [est, setEst] = useState<Estimate | null>(null);
  const [estErr, setEstErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);

  const quote = useCallback(async () => {
    try {
      setEst(await w.estimate(action, versionId));
      setEstErr(null);
    } catch (e) {
      setEstErr(e instanceof Error ? e.message : "No estimate");
    }
  }, [w, action, versionId]);

  useEffect(() => {
    void quote();
  }, [quote]);

  const go = async () => {
    if (!est) return;
    setBusy(true);
    try {
      const j = await run(est.included ? 0 : est.cost_usd);
      setJobId(jobIdOf(j));
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 422)) {
        const next = estimateFrom(e.body);
        if (next) {
          setEst(next);
          say(`The estimate changed to ${estimateLabel(next)}. Press again to accept it.`, { bad: true });
        } else say(e.message, { bad: true });
      } else say(e instanceof Error ? e.message : "Could not start.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const done = (s: JobState) => {
    onDone?.(s);
    if (s === "failed") say(`${label} failed.`, { bad: true });
    void quote();
  };

  return (
    <div className="run" data-action={action}>
      <Button variant={variant} onClick={go} busy={busy} disabled={disabled || !est || !!jobId} title={title}>
        {label} · <span className="cost-inline">{estErr ? "no estimate" : estimateLabel(est)}</span>
      </Button>
      {jobId && (
        <div style={{ marginTop: 10 }} className="live">
          <JobProgress
            key={jobId}
            jobId={jobId}
            title={label}
            onDone={(s) => {
              done(s);
              setTimeout(() => setJobId(null), s === "succeeded" ? 800 : 6000);
            }}
          />
        </div>
      )}
    </div>
  );
}
