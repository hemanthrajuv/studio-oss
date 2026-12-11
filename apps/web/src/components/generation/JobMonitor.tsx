// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./generation.css";
import Link from "next/link";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { money, refusal, type JobRow, type JobRetried, type Quote } from "@/lib/api/generation";
import { QuoteDialog } from "./QuoteDialog";

const FILTERS: { state: string | null; label: string }[] = [
  { state: null, label: "All" },
  { state: "running", label: "Running" },
  { state: "queued", label: "Queued" },
  { state: "failed", label: "Failed" },
  { state: "succeeded", label: "Succeeded" },
  { state: "cancelled", label: "Cancelled" },
];

const KIND_LABEL: Record<string, string> = {
  "gen.run": "Generation",
  "gen.keyframe": "Keyframe",
  "gen.lock_test": "Lock test image",
};

function kindLabel(kind: string) {
  return KIND_LABEL[kind] ?? kind;
}

function targetLabel(j: JobRow): string {
  const t = (j.target ?? {}) as Record<string, unknown>;
  if (t.shot_code) {
    const what = t.tier ? `${t.tier === "final" ? "final" : "draft"} ${String(t.n ?? "")}`.trim() : "";
    return `Shot ${String(t.shot_code)}${what ? ` · ${what}` : ""}`;
  }
  if (t.lock_test_id) return "Lock test";
  return "";
}

function when(iso: string | null | undefined) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/**
 * Job monitor: what is running, queued or failed across the project, live over SSE, with the real
 * error text, retry (a new quote for paid generation) and cancel.
 */
export function JobMonitor() {
  const { project } = useProject();
  const say = useToast();
  const [state, setState] = useState<string | null>(null);
  const [jobs, setJobs] = useState<JobRow[] | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [live, setLive] = useState<"connecting" | "live" | "retrying">("connecting");
  const base = `/projects/${project.id}/jobs`;
  const reloadTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async () => {
    try {
      const q = state ? `?state=${encodeURIComponent(state)}` : "";
      setJobs(await api.get<JobRow[]>(`${base}${q}`));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the jobs.", { bad: true });
    }
  }, [base, state, say]);

  useEffect(() => {
    void load();
  }, [load]);

  // Live: every job event of the project. Progress updates in place; anything else reloads the list.
  useEffect(() => {
    const es = new EventSource(`/api${base}/events`);
    const reload = () => {
      setLive("live");
      if (reloadTimer.current) clearTimeout(reloadTimer.current);
      reloadTimer.current = setTimeout(() => void load(), 250);
    };
    const onProgress = (ev: MessageEvent) => {
      setLive("live");
      try {
        const d = JSON.parse(ev.data) as { job_id: string; pct?: number; progress?: number; message?: string };
        setJobs((js) => {
          if (!js?.some((j) => j.id === d.job_id)) {
            reload();
            return js;
          }
          return js.map((j) => (j.id === d.job_id ? { ...j, state: "running", progress: { ...(j.progress ?? {}), ...d } } : j));
        });
      } catch {
        reload();
      }
    };
    es.onopen = () => setLive("live");
    es.onerror = () => setLive("retrying"); // EventSource reconnects on its own
    es.addEventListener("ready", () => setLive("live")); // sent first by the API, before any job event
    es.addEventListener("progress", onProgress as EventListener);
    for (const name of ["state", "text", "message"]) es.addEventListener(name, reload);
    es.onmessage = reload;
    return () => {
      es.close();
      if (reloadTimer.current) clearTimeout(reloadTimer.current);
    };
  }, [base, load]);

  // Fallback while work is open: a proxy that holds the stream back must not leave the page stale.
  const working = (jobs ?? []).some((j) => j.state === "queued" || j.state === "running");
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => void load(), 4000);
    return () => clearInterval(t);
  }, [working, load]);

  const cancel = async (j: JobRow) => {
    setBusy(j.id);
    try {
      await api.post(`${base}/${j.id}/cancel`);
      say("Cancelled.");
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not cancel.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const retry = async (j: JobRow) => {
    setBusy(j.id);
    try {
      const r = await api.post<JobRetried>(`${base}/${j.id}/retry`);
      if (r.quote && !r.started) setQuote(r.quote);
      else say("Retried.");
      await load();
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      say(r.message ?? (e instanceof Error ? e.message : "Could not retry."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  return (
    <div className="wide">
      <h2 className="sec">Jobs</h2>
      <p className="lede2">
        What is running, queued or failed in this project, as it happens. A failed run shows the provider&rsquo;s own
        error; retrying a paid run asks for a new quote first.
      </p>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div className="jobs-filters" role="group" aria-label="Filter by state">
          {FILTERS.map((f) => (
            <button key={f.label} type="button" aria-pressed={state === f.state} onClick={() => setState(f.state)}>
              {f.label}
            </button>
          ))}
        </div>
        <span className="small muted" data-testid="live" data-live={live}>
          {live === "live" ? "Live" : live === "retrying" ? "Reconnecting…" : "Connecting…"}
        </span>
      </div>
      <div className="card">
        {jobs === null ? (
          <p className="muted" style={{ padding: 20 }}>
            Loading…
          </p>
        ) : jobs.length === 0 ? (
          <EmptyState>{state ? `No ${state} jobs.` : "No jobs yet. Runs started from a shot or a lock appear here."}</EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="gen-table" data-testid="jobs">
              <thead>
                <tr>
                  <th>State</th>
                  <th>What</th>
                  <th>Model</th>
                  <th>Started</th>
                  <th>Cost</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => {
                  const pct = Number((j.progress as { pct?: unknown } | null)?.pct ?? NaN);
                  const t = (j.target ?? {}) as Record<string, unknown>;
                  return (
                    <Fragment key={j.id}>
                      <tr data-job={j.id} data-state={j.state} data-kind={j.kind}>
                        <td>
                          <span className={`state-dot ${j.state}`} />
                          {j.state}
                          {j.state === "running" && Number.isFinite(pct) && (
                            <span className="progress-bar" aria-label={`${Math.round(pct)}%`}>
                              <i style={{ width: `${Math.max(2, Math.min(100, pct))}%` }} />
                            </span>
                          )}
                          {j.attempts > 1 && <div className="why">attempt {j.attempts} of {j.max_attempts}</div>}
                        </td>
                        <td>
                          {kindLabel(j.kind)}
                          {t.shot_id ? (
                            <div className="why">
                              <Link href={`/p/${project.id}/shots/${String(t.shot_id)}`}>{targetLabel(j)}</Link>
                            </div>
                          ) : (
                            targetLabel(j) && <div className="why">{targetLabel(j)}</div>
                          )}
                          {j.retry_of && <div className="why">a retry</div>}
                        </td>
                        <td className="small mono">{j.model_id ?? ""}</td>
                        <td className="small">
                          {when(j.started_at ?? j.created_at)}
                          {j.created_by && <div className="why">{j.created_by.name}</div>}
                        </td>
                        <td className="small">
                          {j.cost_usd !== null && j.cost_usd !== undefined ? money(j.cost_usd) : ""}
                          {j.charged && j.state === "failed" && <div className="why">charged</div>}
                        </td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          {j.error && (
                            <Button size="small" variant="quiet" aria-expanded={open.has(j.id)} onClick={() => toggle(j.id)}>
                              {open.has(j.id) ? "Hide error" : "Error"}
                            </Button>
                          )}
                          {j.can_retry && (
                            <Button size="small" onClick={() => void retry(j)} busy={busy === j.id}>
                              Retry
                            </Button>
                          )}
                          {j.can_cancel && (
                            <Button size="small" variant="quiet" onClick={() => void cancel(j)} busy={busy === j.id}>
                              Cancel
                            </Button>
                          )}
                        </td>
                      </tr>
                      {j.error && open.has(j.id) && (
                        <tr>
                          <td colSpan={6} style={{ borderTop: 0, paddingTop: 0 }}>
                            <pre className="job-error" data-testid="job-error">
                              {j.error}
                            </pre>
                            {j.charged && <Badge tone="flag">This failure was charged, so it is not retried on its own.</Badge>}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={() => {
          setQuote(null);
          say("Retry queued.");
          void load();
        }}
      />
    </div>
  );
}
