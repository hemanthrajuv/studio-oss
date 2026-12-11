// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { pct, seconds, type Check } from "@/lib/api/review";
import { useCan } from "@/lib/session/useCan";

const OPEN = new Set(["queued", "running"]);

interface Criterion {
  key: string;
  label?: string;
  score?: number | null;
  note?: string | null;
  failed?: boolean;
  critical?: boolean;
  failed_tiles?: number[];
}

/**
 * The automatic check of one output: score, pass or "likely fails", each criterion with its note, the
 * usable time spans of a take, the frame grid, and a re-run. A check never approves or rejects.
 */
export function CheckCard({ kind, id, projectId, isVideo }: { kind: string; id: string; projectId: string; isVideo: boolean }) {
  const say = useToast();
  const canRun = useCan("review.autocheck.run", projectId);
  const [check, setCheck] = useState<Check | null | "none">(null);
  const [busy, setBusy] = useState(false);
  const path = `/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/autocheck`;

  const load = useCallback(async () => {
    try {
      setCheck(await api.get<Check>(path));
    } catch (e) {
      setCheck(e instanceof ApiError && e.status === 404 ? "none" : null);
    }
  }, [path]);

  useEffect(() => {
    void load();
  }, [load]);

  const pending = check && check !== "none" && OPEN.has(check.status);
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => void load(), 1500);
    return () => clearInterval(t);
  }, [pending, load]);

  const rerun = async () => {
    setBusy(true);
    try {
      setCheck(await api.post<Check>(path));
      say("Check queued.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the check.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const runButton = (label: string) =>
    canRun ? (
      <Button size="small" onClick={() => void rerun()} busy={busy}>
        {label}
      </Button>
    ) : null;

  if (check === null) return <div className="rv-check" aria-busy="true" />;
  if (check === "none")
    return (
      <div className="rv-check" data-testid="check-card">
        <p className="hint small">Not checked automatically.</p>
        {runButton("Run a check")}
      </div>
    );

  const criteria = (check.criteria ?? []) as unknown as Criterion[];
  return (
    <div className="rv-check" data-testid="check-card" data-status={check.status}>
      {OPEN.has(check.status) ? (
        <p className="small muted">Check {check.status}…</p>
      ) : check.status === "failed" ? (
        <>
          <Badge tone="bad">check failed</Badge>
          {check.error && <p className="error">{check.error}</p>}
          <p className="hint small">Review is not blocked: decide as usual, or run the check again.</p>
        </>
      ) : (
        <>
          <div className="row">
            <span className="score">{pct(check.score)}</span>
            {check.likely_fails ? <Badge tone="flag">likely fails</Badge> : check.passed ? <Badge tone="stamp">passes</Badge> : null}
            <span className="small muted">
              {check.rubric_key} v{check.rubric_version} · pass at {pct(check.threshold)}
            </span>
          </div>
          <ul className="rv-criteria" aria-label="Criteria">
            {criteria.map((c) => (
              <li key={c.key} className={c.failed ? "failed" : undefined} data-criterion={c.key}>
                <b>
                  {c.label ?? c.key}
                  {c.critical ? " (critical)" : ""}
                </b>
                <span>
                  {pct(c.score)}
                  {c.failed ? " · failed" : ""}
                </span>
                {c.note && <span className="note">{c.note}</span>}
              </li>
            ))}
          </ul>
          {isVideo && (
            <div>
              <span className="small muted">Usable: </span>
              {check.usable_spans.length === 0 ? (
                <span className="small">no span is free of critical failures</span>
              ) : (
                <span className="rv-spans" data-testid="usable-spans">
                  {check.usable_spans.map((s, i) => (
                    <Badge key={i} tone="stamp">
                      {seconds(Number(s.start ?? 0))}–{seconds(Number(s.end ?? 0))}
                    </Badge>
                  ))}
                </span>
              )}
            </div>
          )}
          {check.notes && <p className="small muted">{check.notes}</p>}
          <p className="hint small">A check only sorts the queue; people decide.</p>
        </>
      )}
      <div className="row">
        {typeof check.grid?.url === "string" && (
          <a className="btn small quiet" href={String(check.grid.url)} target="_blank" rel="noreferrer">
            Open the frame grid
          </a>
        )}
        {!OPEN.has(check.status) && runButton("Re-run check")}
      </div>
      {check.judge_model && <p className="small muted">Judge: {check.judge_model}</p>}
    </div>
  );
}
