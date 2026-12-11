// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { PoolRow } from "@/lib/api/evals";

const SUBJECT: Record<PoolRow["subject_kind"], string> = {
  prompt: "prompt",
  scenario: "models",
  shot: "takes",
};

/** `/arena` (evals-and-arena 5.5): blind comparison pools, how far each has got, and your own votes. */
export function ArenaPage() {
  const [pools, setPools] = useState<PoolRow[] | null>(null);
  const [denied, setDenied] = useState<string | null>(null);

  useEffect(() => {
    const load = () =>
      api
        .get<PoolRow[]>("/arena/pools")
        .then(setPools, (e) =>
          setDenied(e instanceof ApiError && e.status === 403 ? "The arena is for the production team." : String(e.message ?? e)),
        );
    void load();
    // pools being prepared (blind copies) open in a few seconds
    const t = setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 4000);
    return () => clearInterval(t);
  }, []);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Arena</h1>
        <p className="lede2">
          Two outputs for the same input, side by side, with nothing to say which prompt or model made them. Pick the better one; the names
          show after you vote. Enough votes from enough people decide which is better.
        </p>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : !pools ? (
          <p className="muted">Loading…</p>
        ) : pools.length === 0 ? (
          <EmptyState>
            <span data-testid="no-pools">
              No comparisons yet. Start one with “Compare in arena” on an eval run or the model picks, or “Compare blind” on two takes.
            </span>
          </EmptyState>
        ) : (
          <div className="card pad">
            <table className="ll-tlist" data-testid="pools">
              <thead>
                <tr>
                  <th>Comparison</th>
                  <th>Of</th>
                  <th className="r">Battles</th>
                  <th className="r">Left for you</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {pools.map((p) => (
                  <tr key={p.id} data-testid="pool" data-pool={p.id} data-status={p.status}>
                    <td>
                      <Link href={`/arena/${p.id}`}>{p.title}</Link>{" "}
                      {p.status !== "open" && (
                        <Badge tone={p.status === "closed" ? "neutral" : "flag"}>{p.status === "preparing" ? "preparing" : "closed"}</Badge>
                      )}
                      {p.error && <div className="small err">{p.error}</div>}
                    </td>
                    <td className="small">
                      {SUBJECT[p.subject_kind]} · {p.subject_ref}
                    </td>
                    <td className="r">{p.battles}</td>
                    <td className="r">{p.left_for_me ?? "—"}</td>
                    <td className="r">
                      {p.status === "open" && (p.left_for_me ?? 0) > 0 ? (
                        <Link className="btn small" href={`/arena/vote?pool=${p.id}`}>
                          Vote
                        </Link>
                      ) : (
                        <Link href={`/arena/${p.id}`}>Results</Link>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
