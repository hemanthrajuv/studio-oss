// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { secs, usd, type TraceList } from "@/lib/api/learning";
import { when } from "@/lib/projects";

const STATUSES = ["all", "succeeded", "failed", "running"] as const;

/** Screen 14, list: every traced job the reader may see, filtered by project, status and kind, with totals. */
export function TracesPage() {
  const router = useRouter();
  const params = useSearchParams();
  const status = params.get("status") ?? "all";
  const kind = params.get("kind") ?? "all";
  const project = params.get("project") ?? "all";
  const [data, setData] = useState<TraceList | null>(null);
  const [kinds, setKinds] = useState<string[]>([]);
  const [projects, setProjects] = useState<{ id: string; title: string }[]>([]);
  const [denied, setDenied] = useState<string | null>(null);

  useEffect(() => {
    const q = new URLSearchParams();
    if (status !== "all") q.set("status", status);
    if (kind !== "all") q.set("kind", kind);
    if (project !== "all") q.set("project", project);
    q.set("limit", "100");
    api.get<TraceList>(`/traces?${q}`).then(setData, (e) =>
      setDenied(e instanceof ApiError && e.status === 403 ? "Traces are for the production team." : String(e.message ?? e)),
    );
  }, [status, kind, project]);

  // The kind and project choices come from the unfiltered list, so a filter never hides its own options.
  useEffect(() => {
    api.get<TraceList>("/traces?limit=200").then(
      (d) => {
        setKinds([...new Set(d.traces.map((t) => t.kind))].sort());
        const seen = new Map<string, string>();
        d.traces.forEach((t) => t.project_id && seen.set(t.project_id, t.project_title ?? "Untitled"));
        setProjects([...seen].map(([id, title]) => ({ id, title })));
      },
      () => undefined,
    );
  }, []);

  const set = (k: string, v: string) => {
    const q = new URLSearchParams(params.toString());
    if (v === "all") q.delete(k);
    else q.set(k, v);
    router.replace(`/traces${q.size ? `?${q}` : ""}`);
  };

  const rows = useMemo(() => data?.traces ?? [], [data]);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Traces</h1>
        <p className="lede2">
          Every job leaves a trace: the model calls, generations, AI judges and people that touched it, with time, cost and
          the prompt version used. A flag marks where it went wrong.
        </p>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : (
          <>
            <div className="ll-filters" role="group" aria-label="Status">
              {STATUSES.map((s) => (
                <button key={s} type="button" aria-pressed={status === s} onClick={() => set("status", s)}>
                  {s === "all" ? "Any status" : s}
                </button>
              ))}
            </div>
            <div className="row" style={{ gap: 14, marginBottom: 18 }}>
              <label className="row small">
                Kind{" "}
                <select aria-label="Kind" value={kind} onChange={(e) => set("kind", e.target.value)}>
                  <option value="all">All kinds</option>
                  {kinds.map((k) => (
                    <option key={k} value={k}>
                      {k}
                    </option>
                  ))}
                </select>
              </label>
              <label className="row small">
                Project{" "}
                <select aria-label="Project" value={project} onChange={(e) => set("project", e.target.value)}>
                  <option value="all">All projects</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {!data ? (
              <p className="muted">Loading…</p>
            ) : (
              <div className="card pad">
                <div className="nums" data-testid="trace-totals">
                  <div>
                    <b>{data.totals.count}</b>
                    <span>traces</span>
                  </div>
                  <div>
                    <b>{data.totals.failed}</b>
                    <span>failed</span>
                  </div>
                  <div>
                    <b>{usd(data.totals.cost_usd)}</b>
                    <span>cost</span>
                  </div>
                  <div>
                    <b>{secs(data.totals.duration_ms)}</b>
                    <span>time</span>
                  </div>
                </div>
                {rows.length === 0 ? (
                  <p className="muted">No traces match.</p>
                ) : (
                  <table className="ll-tlist" data-testid="trace-list">
                    <thead>
                      <tr>
                        <th>Job</th>
                        <th>Project</th>
                        <th>Status</th>
                        <th>Started</th>
                        <th className="r">Time</th>
                        <th className="r">Cost</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((t) => (
                        <tr key={t.id}>
                          <td>
                            <Link href={`/traces/${t.id}`}>{t.title}</Link>
                            <br />
                            <span className="small muted mono">{t.kind}</span>
                            {t.flagged > 0 && (
                              <>
                                {" "}
                                <span className="small" title="Spans flagged" aria-label={`${t.flagged} flagged`}>
                                  ⚑ {t.flagged}
                                </span>
                              </>
                            )}
                          </td>
                          <td>{t.project_title ?? "—"}</td>
                          <td>
                            <Badge tone={t.status === "failed" ? "bad" : t.status === "succeeded" ? "stamp" : "neutral"}>{t.status}</Badge>
                          </td>
                          <td className="small">{when(t.started_at)}</td>
                          <td className="r">{secs(t.duration_ms)}</td>
                          <td className="r">{usd(t.cost_usd, 3)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}
