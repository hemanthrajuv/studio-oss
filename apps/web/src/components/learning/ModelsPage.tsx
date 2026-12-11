// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ModelsArenaDialog } from "@/components/arena/ModelsArenaDialog";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { enc, pct, usd, type ModelRow, type Ranking } from "@/lib/api/learning";
import { useCan } from "@/lib/session/useCan";

function Meter({ v, team }: { v: number | null; team?: boolean }) {
  return (
    <>
      <span className={team ? "ll-meter t" : "ll-meter"} aria-hidden>
        <i style={{ width: `${Math.round((v ?? 0) * 100)}%` }} />
      </span>
      {v == null ? "—" : v.toFixed(2)}
    </>
  );
}

/** Screen 11: for each kind of shot, the suggested model — benchmark first, then the team's verdicts take over. */
export function ModelsPage() {
  const router = useRouter();
  const params = useSearchParams();
  const scenario = params.get("scenario") ?? "general";
  const kind = params.get("kind") === "video" ? "video" : "image";
  const [r, setR] = useState<Ranking | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const want = `${scenario}|${kind}`;
  const [err, setErr] = useState<string | null>(null);
  const canArena = useCan("arena.manage");
  const canRun = useCan("evals.run");
  const [arena, setArena] = useState(false);

  useEffect(() => {
    let live = true;
    api.get<Ranking>(`/model-picks?scenario=${enc(scenario)}&kind=${kind}`).then(
      (d) => {
        if (!live) return;
        setR(d);
        setLoadedFor(`${scenario}|${kind}`);
      },
      (e) =>
        live && setErr(e instanceof ApiError && e.status === 403 ? "Model picks are for the production team." : String(e.message ?? e)),
    );
    return () => {
      live = false;
    };
  }, [scenario, kind]);
  const stale = loadedFor !== want; // the table still shows the previous choice until the new one arrives

  const go = (s: string, k: string) => router.replace(`/models?scenario=${enc(s)}&kind=${k}`);
  const ranked = (r?.models ?? []).filter((m) => !m.skipped);
  const skipped = (r?.models ?? []).filter((m) => m.skipped);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Model picks</h1>
        <p className="lede2">
          For each kind of shot, the suggested model. It starts from public benchmarks; as your team approves and rejects
          outputs, their ratings take over.
        </p>
        {err ? (
          <EmptyState>{err}</EmptyState>
        ) : !r ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <div className="ll-filters" role="group" aria-label="Output">
              {(["image", "video"] as const).map((k) => (
                <button key={k} type="button" aria-pressed={kind === k} onClick={() => go(r.scenario.key, k)}>
                  {k === "image" ? "Keyframes (image)" : "Takes (video)"}
                </button>
              ))}
            </div>
            <div className="ll-filters" role="group" aria-label="Scenario">
              {r.scenarios.map((s) => (
                <button key={s.key} type="button" aria-pressed={r.scenario.key === s.key} onClick={() => go(s.key, kind)}>
                  {s.label}
                </button>
              ))}
            </div>
            <div className="card pad" aria-busy={stale} data-testid="model-card" data-for={loadedFor ?? ""} style={stale ? { opacity: 0.5 } : undefined}>
              {!r.suggested && ranked.length > 0 && (
                <p className="hint" data-testid="no-suggestion">
                  Nothing to suggest yet for {r.scenario.label.toLowerCase()}: no benchmark and no team verdicts.
                </p>
              )}
              {r.models.length === 0 ? (
                <p className="muted">No {kind} models are enabled in this workspace.</p>
              ) : (
                <table className="ll-rank" data-testid="model-ranking">
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Benchmark</th>
                      <th>Team rating</th>
                      <th>Score</th>
                      <th>Approved</th>
                      <th>Cost / output</th>
                      <th>Why</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ranked.map((m) => (
                      <Line key={m.model_id} m={m} pick={m.model_id === r.suggested} />
                    ))}
                    {skipped.map((m) => (
                      <Line key={m.model_id} m={m} pick={false} />
                    ))}
                  </tbody>
                </table>
              )}
              <p className="ll-formula" data-testid="model-formula">
                {r.formula}. Approval rate and cost are shown, not mixed in.
              </p>
              {canArena && canRun && ranked.length >= 2 && !stale && (
                <Button size="small" variant="quiet" onClick={() => setArena(true)} data-testid="compare-models">
                  Compare in arena
                </Button>
              )}
            </div>
            {arena && (
              <ModelsArenaDialog scenario={r.scenario.key} scenarioLabel={r.scenario.label} models={ranked} onClose={() => setArena(false)} />
            )}
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}

function Line({ m, pick }: { m: ModelRow; pick: boolean }) {
  return (
    <tr className={pick ? "pick" : m.skipped ? "skip" : undefined} data-model={m.model_id} data-testid={pick ? "model-suggested" : undefined}>
      <td>
        <b>{m.label || m.model_id}</b>
        <br />
        <span className="small muted">{pick ? <span style={{ color: "var(--stamp)" }}>Suggested</span> : m.provider}</span>
      </td>
      <td>
        <Meter v={m.benchmark} />
        {m.benchmark_name && (
          <>
            <br />
            <span className="small muted">{m.benchmark_name}</span>
          </>
        )}
      </td>
      <td>
        <Meter v={m.team_rating} team />
        <br />
        <span className="small muted">
          {m.votes} vote{m.votes === 1 ? "" : "s"}
        </span>
      </td>
      <td className="mono">
        <b>{m.blended == null ? "—" : m.blended.toFixed(2)}</b>
      </td>
      <td>{pct(m.approval_rate)}</td>
      <td>
        {usd(m.avg_cost_usd)}
        {m.avg_seconds != null && (
          <>
            <br />
            <span className="small muted">{Math.round(m.avg_seconds)}s</span>
          </>
        )}
      </td>
      <td className="small">{m.skipped ? `Skipped: ${m.skipped}` : m.reason}</td>
    </tr>
  );
}
