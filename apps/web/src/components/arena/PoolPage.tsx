// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { PoolDetail, Rating } from "@/lib/api/evals";
import { enc } from "@/lib/api/learning";
import { useCan } from "@/lib/session/useCan";

/**
 * `/arena/[poolId]` (evals-and-arena 5.5): Bradley-Terry ratings with 95% intervals, wins, losses, both-bad and
 * votes, the left-side win rate (position bias), and which wins are significant.
 */
export function PoolPage({ poolId }: { poolId: string }) {
  const say = useToast();
  const canManage = useCan("arena.manage");
  const canPromote = useCan("prompts.promote");
  const [p, setP] = useState<PoolDetail | null>(null);
  const [denied, setDenied] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () =>
      api
        .get<PoolDetail>(`/arena/pools/${encodeURIComponent(poolId)}`)
        .then(setP, (e) =>
          setDenied(
            e instanceof ApiError && e.status === 403
              ? "The arena is for the production team."
              : e instanceof ApiError && e.status === 404
                ? "There is no such comparison."
                : String(e.message ?? e),
          ),
        ),
    [poolId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // blind copies are made and ratings refreshed by jobs: keep an open pool's board current
  const live = p?.status === "preparing" || p?.status === "open";
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => void load(), 4000);
    return () => clearInterval(t);
  }, [live, load]);

  const close = async () => {
    setBusy(true);
    try {
      await api.patch(`/arena/pools/${encodeURIComponent(poolId)}`, { status: "closed" });
      say("Comparison closed.");
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not close it.");
    } finally {
      setBusy(false);
    }
  };

  // one scale for every interval bar: the widest interval on the board
  // contenders are rated by a job after each decisive vote; until then rating and interval are null
  const rated = (p?.ratings ?? []).filter((r): r is Rating & { rating: number; ci_low: number; ci_high: number } => r.rating != null && r.ci_low != null && r.ci_high != null);
  const lo = rated.length ? Math.min(...rated.map((r) => r.ci_low)) : 0;
  const hi = rated.length ? Math.max(...rated.map((r) => r.ci_high)) : 1;
  const at = (x: number) => `${(((x - lo) / (hi - lo || 1)) * 100).toFixed(1)}%`;
  const name = (id: string) => p?.ratings.find((r) => r.contender_id === id)?.display_name ?? id.slice(0, 6);
  const isLive = (r?: Rating) => !!r && !!p?.live_version_id && r.ref_kind === "prompt_version" && r.ref_id === p.live_version_id;
  const sig = (r: Rating) =>
    p?.significance.find((s) => s.significant && s.winner === r.contender_id && isLive(p.ratings.find((x) => x.contender_id === s.loser)));
  const real = p?.significance.filter((s) => s.significant) ?? [];
  // the closest call still short of significance: the top contender against the next one
  const open = p?.significance.find((s) => !s.significant && s.winner === rated[0]?.contender_id);

  return (
    <WorkspaceShell>
      <div className="wide">
        <p className="small">
          <Link href="/arena">Arena</Link>
        </p>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : !p ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h1 className="big">{p.title}</h1>
              <span className="row" style={{ gap: 8 }}>
                {p.status === "open" && (
                  <Link className="btn primary" href={`/arena/vote?pool=${p.id}`}>
                    Vote
                  </Link>
                )}
                {canManage && p.status === "open" && (
                  <Button variant="quiet" busy={busy} onClick={close}>
                    Close
                  </Button>
                )}
              </span>
            </div>
            <div className="nums" data-testid="pool-nums">
              <div>
                <b>{p.battles}</b>
                <span>battles</span>
              </div>
              <div>
                <b>{p.decisive_votes}</b>
                <span>
                  decisive votes from {p.voters} {p.voters === 1 ? "person" : "people"}
                </span>
              </div>
              <div>
                <b data-testid="left-win-rate">{p.left_win_rate == null ? "—" : `${Math.round(p.left_win_rate * 100)}%`}</b>
                <span>left side wins (50% is no bias)</span>
              </div>
              <div>
                <b>{p.status}</b>
                <span>status</span>
              </div>
            </div>
            {p.error && (
              <p className="err" role="alert">
                {p.error}
              </p>
            )}
            {rated.length === 0 ? (
              <p className="muted">{p.status === "preparing" ? "Preparing the blind copies…" : "No decisive votes yet."}</p>
            ) : (
              <div className="card pad">
                <table className="ll-rank" data-testid="leaderboard">
                  <thead>
                    <tr>
                      <th>Contender</th>
                      <th>Rating, 95% interval</th>
                      <th className="r">Wins</th>
                      <th className="r">Losses</th>
                      <th className="r">Both bad</th>
                      <th className="r">Votes</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rated.map((r) => {
                        const s = sig(r);
                        return (
                          <tr key={r.contender_id} data-testid="rating" data-contender={r.contender_id}>
                            <td>
                              <b>{r.display_name}</b>
                              {isLive(r) && <span className="small muted"> · live</span>}
                              {s && (
                                <div className="small">
                                  <Badge tone="stamp">beats live</Badge>
                                  {canPromote && p.prompt_key && r.ref_kind === "prompt_version" && r.ref_id && (
                                    <>
                                      {" "}
                                      <Link href={`/prompts/${enc(p.prompt_key)}?v=${enc(r.ref_id)}`}>Promote</Link>
                                    </>
                                  )}
                                </div>
                              )}
                            </td>
                            <td
                              data-testid="rating-interval"
                              title={`${r.rating.toFixed(2)} (${r.ci_low.toFixed(2)} to ${r.ci_high.toFixed(2)})`}
                            >
                              <span
                                style={{
                                  position: "relative",
                                  display: "block",
                                  height: 10,
                                  background: "var(--rule)",
                                  minWidth: 160,
                                }}
                              >
                                <i
                                  style={{
                                    position: "absolute",
                                    left: at(r.ci_low),
                                    width: `calc(${at(r.ci_high)} - ${at(r.ci_low)})`,
                                    top: 2,
                                    bottom: 2,
                                    background: "var(--pencil)",
                                  }}
                                />
                                <i
                                  style={{
                                    position: "absolute",
                                    left: at(r.rating),
                                    width: 2,
                                    top: 0,
                                    bottom: 0,
                                    background: "var(--ink)",
                                  }}
                                />
                              </span>
                              <span className="small">
                                {r.rating.toFixed(2)} ({r.ci_low.toFixed(2)} to {r.ci_high.toFixed(2)})
                              </span>
                            </td>
                            <td className="r">{r.wins}</td>
                            <td className="r">{r.losses}</td>
                            <td className="r">{r.both_bad}</td>
                            <td className="r">{r.votes}</td>
                          </tr>
                        );
                      })}
                  </tbody>
                </table>
              </div>
            )}
            <section data-testid="significance" style={{ marginTop: 18 }}>
              <h2>Which wins are real</h2>
              {real.length === 0 ? (
                <div className="small muted" data-testid="not-significant">
                  <p style={{ margin: 0 }}>
                    No win is significant yet: a win needs its interval clear of zero, enough decisive votes between the two, and votes from
                    enough different people.
                  </p>
                  {open && (
                    <p style={{ margin: "4px 0 0" }}>
                      {name(open.winner)} leads {name(open.loser)} by {open.diff.toFixed(2)} (95% interval {open.diff_ci[0].toFixed(2)} to{" "}
                      {open.diff_ci[1].toFixed(2)}) on {open.direct_votes} of {open.needed_votes} votes from {open.voters} of{" "}
                      {open.needed_voters} people{open.shortfall.length > 0 && <>: {open.shortfall.join("; ")}</>}
                    </p>
                  )}
                </div>
              ) : (
                <ul className="small" data-testid="significant">
                  {real.map((s) => (
                    <li key={`${s.winner}-${s.loser}`}>
                      {name(s.winner)} beats {name(s.loser)} by {s.diff.toFixed(2)} (95% interval {s.diff_ci[0].toFixed(2)} to{" "}
                      {s.diff_ci[1].toFixed(2)}) on {s.direct_votes} decisive votes from {s.voters} {s.voters === 1 ? "person" : "people"}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}
