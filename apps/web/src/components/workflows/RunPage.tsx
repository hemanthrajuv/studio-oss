// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// workflows 4.7: /p/[projectId]/runs/[runId]. The steps in order, each with its rounds (state, judge score,
// the judge's reasons, the notes a sent-back round was given, model, cost, links to the output and its trace);
// spend against the budget; Pause, Resume and Cancel; the reason when paused. Refreshes while the run is live.

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import "@/components/board/board.css"; // .bar
import "@/components/generation/generation.css"; // .quote-warn, .checks
import { api, ApiError } from "@/lib/api/client";
import { money } from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import { gateLabel, outputHref, PAUSE_LABEL, STATE_LABEL, workflows, type Round, type RunDetail } from "@/lib/workflows/api";

const LIVE = new Set(["running", "waiting_review"]);

const ROUND_TONE: Record<string, BadgeTone> = {
  passed: "stamp",
  failed: "bad",
  capped: "flag",
  waiting_review: "flag",
  cancelled: "neutral",
};

const ROUND_LABEL: Record<string, string> = {
  queued: "queued",
  running: "running",
  judging: "judging",
  waiting_review: "waiting for review",
  passed: "passed",
  failed: "sent back",
  cancelled: "cancelled",
  capped: "round cap",
};

/** A round's trace: the API gives the round's first job; its trace (if the tracer kept one) is looked up. */
function TraceLink({ jobId }: { jobId: string }) {
  const [id, setId] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    api.get<{ id: string }>(`/jobs/${jobId}/trace`).then(
      (t) => setId(t.id),
      () => setId(null),
    );
  }, [jobId]);
  if (!id) return null;
  return <Link href={`/traces/${id}`}>Trace</Link>;
}

function RoundRow({ projectId, r, team }: { projectId: string; r: Round; team: boolean }) {
  const out = outputHref(projectId, r.output);
  const reasons = r.judge_reasons?.reasons ?? [];
  return (
    <li data-round={r.round} data-state={r.state}>
      <div className="row" style={{ flexWrap: "wrap" }}>
        <b>Round {r.round}</b>
        <Badge tone={ROUND_TONE[r.state] ?? "neutral"}>{ROUND_LABEL[r.state] ?? r.state}</Badge>
        {r.judge_score !== null && (
          <span data-testid="score">
            <Badge tone={r.state === "failed" ? "bad" : "stamp"}>
              {r.judge_advisory ? "judge advises " : "judge "}
              {r.judge_score.toFixed(2)}
            </Badge>
          </span>
        )}
        {r.needs_look && <Badge tone="flag">needs a look</Badge>}
        {r.model && <span className="small muted mono">{r.model}</span>}
        <span className="small muted">{money(r.cost_usd)}</span>
        {out && <Link href={out}>Output{r.output?.version ? ` v${r.output.version}` : ""}</Link>}
        {team && r.trace_id && <TraceLink jobId={r.trace_id} />}
      </div>
      {r.revision_notes.length > 0 && (
        <div className="small" data-testid="revision-notes">
          Asked to fix:
          <ul>
            {r.revision_notes.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </div>
      )}
      {reasons.length > 0 && (
        <details className="small" data-testid="judge-reasons" open={r.state === "failed" || r.state === "capped"}>
          <summary>Why the judge scored it {r.judge_score?.toFixed(2)}</summary>
          <ul>
            {reasons.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </details>
      )}
      {r.judge_reasons?.error && <p className="err small">The judge failed: {r.judge_reasons.error}</p>}
      {r.error && <p className="err small">{r.error}</p>}
    </li>
  );
}

export function RunPage({ projectId, runId }: { projectId: string; runId: string }) {
  const say = useToast();
  const team = useCan("traces.view");
  const canRun = useCan("workflows.run", projectId); // controls: the API still decides (starter or manager)
  const [run, setRun] = useState<RunDetail | null>(null);
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [raise, setRaise] = useState("");

  const load = useCallback(async () => {
    try {
      setRun(await workflows.run(runId));
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 403)) setMissing(true);
    }
  }, [runId]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (!run || !LIVE.has(run.state)) return;
    const t = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(t);
  }, [run, load]);

  if (missing) {
    return (
      <div className="wide">
        <EmptyState action={<Link className="btn" href={`/p/${projectId}/board`}>Board</Link>}>There is no such run on this project.</EmptyState>
      </div>
    );
  }
  if (!run) return <div className="wide" aria-busy="true" />;

  const act = async (what: "pause" | "resume" | "cancel") => {
    setBusy(what);
    try {
      await workflows.control(run.id, what);
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : `Could not ${what} the run.`, { bad: true });
    } finally {
      setBusy(null);
    }
  };
  const raiseBudget = async () => {
    setBusy("budget");
    try {
      await workflows.budget(run.id, Number(raise));
      setRaise("");
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not raise the budget.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const spentShare = run.budget_usd > 0 ? Math.min(100, (run.spent_usd / run.budget_usd) * 100) : 0;
  const tone: BadgeTone = run.state === "succeeded" ? "stamp" : run.state === "failed" ? "bad" : LIVE.has(run.state) ? "neutral" : "flag";
  return (
    <div className="wide" data-testid="run-page" data-state={run.state}>
      <p className="small">
        <Link href={`/p/${projectId}/board`}>Board</Link> / Workflow run
      </p>
      <div className="page-head">
        <h2 className="sec">
          {run.template_name} v{run.template_version}
        </h2>
        <span className="row">
          <span data-testid="run-state">
            <Badge tone={tone}>{STATE_LABEL[run.state]}</Badge>
          </span>
          <span className="muted small">
            {run.mode === "draft" ? "draft run: the judge sends work back" : "reviewed run: a person passes each gate"} · up to {run.max_rounds} rounds
          </span>
        </span>
      </div>

      {(run.state === "paused" || run.state === "waiting_review") && (
        <p className="quote-warn" role="status" data-testid="pause-reason">
          <b>{run.state === "paused" && run.pause_reason ? PAUSE_LABEL[run.pause_reason] : "Waiting for review"}.</b>{" "}
          {run.pause_detail ?? (run.state === "waiting_review" ? "Approve the output at its gate and the run goes on with the approved version." : "")}
        </p>
      )}

      <div className="row" style={{ alignItems: "center", gap: 18, flexWrap: "wrap", margin: "8px 0 16px" }}>
        <div data-testid="run-cost" style={{ minWidth: 240 }}>
          <div className="small">
            Spent {money(run.spent_usd)}
            {run.budget_usd > 0 ? ` of ${money(run.budget_usd)}` : run.quote?.paid ? " (no budget)" : ""}
          </div>
          {run.budget_usd > 0 && (
            <div className="bar" aria-label={`Spent ${Math.round(spentShare)}% of the budget`}>
              <i style={{ width: `${spentShare}%` }} />
            </div>
          )}
        </div>
        {canRun && LIVE.has(run.state) && (
          <Button size="small" busy={busy === "pause"} onClick={() => void act("pause")}>
            Pause
          </Button>
        )}
        {canRun && run.state === "paused" && run.pause_reason !== "budget" && (
          <Button size="small" variant="stamp" busy={busy === "resume"} onClick={() => void act("resume")}>
            {run.pause_reason === "round_cap" ? "Use the best round and go on" : "Resume"}
          </Button>
        )}
        {canRun && run.state === "waiting_review" && (
          <Button size="small" busy={busy === "resume"} onClick={() => void act("resume")} title="For outputs with no gate to approve them at">
            Accept and go on
          </Button>
        )}
        {canRun && (LIVE.has(run.state) || run.state === "paused") && (
          <Button size="small" variant="danger" busy={busy === "cancel"} onClick={() => void act("cancel")}>
            Cancel the run
          </Button>
        )}
        {canRun && run.state === "paused" && run.pause_reason === "budget" && (
          <span className="row">
            <Input type="number" min={0} step={0.01} aria-label="New budget (USD)" value={raise} onChange={(e) => setRaise(e.target.value)} style={{ width: 110 }} />
            <Button size="small" variant="stamp" busy={busy === "budget"} disabled={!raise} onClick={() => void raiseBudget()}>
              Raise the budget and go on
            </Button>
          </span>
        )}
      </div>

      <ol className="vlist" data-testid="run-steps">
        {run.steps.map((s) => (
          <li key={s.key} data-step={s.key} data-state={s.state}>
            <Card title={s.title} meta={`gate: ${gateLabel(s.gate)}`}>
              {s.rounds.length === 0 ? (
                <p className="muted small">Not started.</p>
              ) : (
                <ul className="vlist">
                  {s.rounds.map((r) => (
                    <RoundRow key={r.id} projectId={projectId} r={r} team={team} />
                  ))}
                </ul>
              )}
            </Card>
          </li>
        ))}
      </ol>
    </div>
  );
}
