// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { pct, type ClusterRow } from "@/lib/api/learning";
import { when } from "@/lib/projects";

export const STAGE_LABEL: Record<string, string> = {
  flagged: "flagged",
  suggested: "fix suggested",
  candidate: "candidate prompt",
  evaluated: "evaluated",
  live: "live",
};

/** Screen 13, list: rejections grouped by reason and prompt, busiest first, with where each fix stands. */
export function FeedbackPage() {
  const [rows, setRows] = useState<ClusterRow[] | null>(null);
  const [denied, setDenied] = useState<string | null>(null);

  useEffect(() => {
    api.get<ClusterRow[]>("/feedback/clusters").then(
      (r) => setRows([...r].sort((a, b) => b.this_week - a.this_week || b.count - a.count)),
      (e) => setDenied(e instanceof ApiError && e.status === 403 ? "Feedback is for the production team." : String(e.message ?? e)),
    );
  }, []);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Feedback</h1>
        <p className="lede2">
          Every rejection with a reason lands here, grouped by what went wrong and the prompt that made it. A group can turn
          into a fix: a suggestion, a candidate prompt, an eval, then a new live version.
        </p>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : !rows ? (
          <p className="muted">Loading…</p>
        ) : rows.length === 0 ? (
          <EmptyState>No rejections with a reason yet. When someone rejects a keyframe or take, it shows up here.</EmptyState>
        ) : (
          <div className="card pad" data-testid="clusters">
            {rows.map((c) => (
              <Link key={c.id} className="ll-cluster" href={`/feedback/${c.id}`}>
                <span>
                  <b>{c.reason_label}</b>
                  <br />
                  <span className="small muted">
                    {c.prompt_key ? <span className="mono">{c.prompt_key}</span> : "no prompt recorded"} · last {when(c.last_flag_at)}
                  </span>
                </span>
                <span style={{ textAlign: "right" }}>
                  <span className="n">{c.count}</span>
                  <br />
                  <span className="small muted">
                    {c.this_week} this week ({pct(c.week_share)})
                  </span>{" "}
                  <Badge tone={c.stage === "live" ? "stamp" : c.stage === "flagged" ? "flag" : "neutral"}>{STAGE_LABEL[c.stage] ?? c.stage}</Badge>
                </span>
              </Link>
            ))}
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
