// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useRef, useState } from "react";
import { Badge, type BadgeTone } from "./Badge";
import { Button } from "./Button";
import { InstructionsIgnored, type JobWarning } from "./InstructionsIgnored";

export type JobState = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface JobView {
  state: JobState;
  progress: string[];
  text: string;
  error?: string | null;
  /** `warning` events (agent-security: instructions found in untrusted text and ignored). */
  warnings?: JobWarning[];
}

const TERMINAL: JobState[] = ["succeeded", "failed", "cancelled"];
const TONE: Record<JobState, BadgeTone> = {
  queued: "neutral",
  running: "stamp",
  succeeded: "stamp",
  failed: "bad",
  cancelled: "neutral",
};

/** Fold one server-sent job event into the view. Events carry kind progress | state | text | warning. */
export function applyJobEvent(view: JobView, kind: string, payload: Record<string, unknown>): JobView {
  if (kind === "progress") {
    const msg = String(payload.message ?? payload.msg ?? payload.text ?? "");
    return msg ? { ...view, progress: [...view.progress, msg] } : view;
  }
  if (kind === "warning") return { ...view, warnings: [...(view.warnings ?? []), payload as JobWarning] };
  if (kind === "text") return { ...view, text: view.text + String(payload.chunk ?? payload.text ?? "") };
  if (kind === "state") {
    const state = String(payload.state ?? view.state) as JobState;
    return { ...view, state, error: (payload.error as string | undefined) ?? view.error };
  }
  return view;
}

export interface JobProgressProps {
  jobId: string;
  title?: string;
  /** Stream URL; defaults to the API's SSE route. */
  src?: string;
  onCancel?: () => void;
  onDone?: (state: JobState) => void;
}

/**
 * A job's live view, streamed over SSE (EventSource reconnects with Last-Event-ID). `onDone` runs once when
 * the job reaches a terminal state. Shared by JobProgress and the copilot drawer (which streams replies).
 */
export function useJob(jobId: string | null, src?: string, onDone?: (state: JobState) => void): JobView {
  const [view, setView] = useState<JobView>({ state: "queued", progress: [], text: "" });
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  useEffect(() => {
    setView({ state: "queued", progress: [], text: "" });
    if (!jobId) return;
    let fired = false; // the updater below can run twice (React's dev double-invoke): onDone still runs once
    const es = new EventSource(src ?? `/api/jobs/${encodeURIComponent(jobId)}/events`);
    const handle = (kind: string) => (ev: MessageEvent) => {
      let data: Record<string, unknown> = {};
      try {
        data = JSON.parse(ev.data);
      } catch {
        data = { message: ev.data };
      }
      // Accept both named events (event: progress) and unnamed ones carrying {kind, payload}.
      const k = kind === "message" ? String(data.kind ?? "progress") : kind;
      const payload = (kind === "message" && data.payload ? data.payload : data) as Record<string, unknown>;
      setView((v) => {
        const next = applyJobEvent(v, k, payload);
        if (TERMINAL.includes(next.state) && !TERMINAL.includes(v.state) && !fired) {
          fired = true;
          es.close();
          queueMicrotask(() => doneRef.current?.(next.state));
        }
        return next;
      });
    };
    for (const k of ["progress", "state", "text", "warning", "message"]) es.addEventListener(k, handle(k) as EventListener);
    return () => es.close();
  }, [jobId, src]);
  return view;
}

/** Live progress of one background job. */
export function JobProgress({ jobId, title = "Job", src, onCancel, onDone }: JobProgressProps) {
  const view = useJob(jobId, src, onDone);

  const live = !TERMINAL.includes(view.state);
  return (
    <div className="job" data-testid="job-progress" data-state={view.state}>
      <div className="job-head">
        <b>
          {live && <span className="dot" aria-hidden="true" />}
          {title}
        </b>
        <span className="row">
          <Badge tone={TONE[view.state]}>{view.state}</Badge>
          {live && onCancel && (
            <Button size="small" variant="quiet" onClick={onCancel}>
              Cancel
            </Button>
          )}
        </span>
      </div>
      <ol aria-live="polite">
        {view.progress.map((p, i) => (
          <li key={i}>{p}</li>
        ))}
      </ol>
      {view.warnings && <InstructionsIgnored warnings={view.warnings} />}
      {view.text && <pre>{view.text}</pre>}
      {view.error && <p className="err">{view.error}</p>}
    </div>
  );
}
