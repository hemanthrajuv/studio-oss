// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { Monitor, MonitorQuote } from "@/lib/api/evals";
import type { CatalogModel } from "@/lib/api/generation";
import { enc, usd, type EvalSet, type PromptRow } from "@/lib/api/learning";
import { useCan } from "@/lib/session/useCan";

const STATUS: Record<Monitor["status"], string> = {
  active: "active",
  paused: "paused",
  waiting_budget: "waiting for budget",
};

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");

/**
 * The Online tab (evals-and-arena 3.2-3.4): monitors re-run a prompt's eval set on a schedule against a monthly
 * budget someone approved, and flag drift against the first run. Creating one shows the quote first.
 */
/** `onRuns` hears when a monitor gains a run, so the Runs tab can show it too. */
export function OnlinePanel({ focus, onRuns }: { focus?: string | null; onRuns?: () => void }) {
  const say = useToast();
  // creating, pausing or resuming a monitor is a standing approval to spend (evals.manage and generation.run)
  const mayManage = useCan("evals.manage");
  const mayGenerate = useCan("generation.run");
  const canManage = mayManage && mayGenerate;
  const [monitors, setMonitors] = useState<Monitor[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const lastSig = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const ms = await api.get<Monitor[]>("/evals/monitors");
      const sig = ms.flatMap((m) => m.runs.map((r) => `${r.id}:${r.status}`)).join(",");
      if (lastSig.current !== null && lastSig.current !== sig) onRuns?.();
      lastSig.current = sig;
      setMonitors(ms);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [onRuns]);

  useEffect(() => {
    void load();
  }, [load]);

  // a monitor with a run still going, or one due now, is checked again every few seconds
  useEffect(() => {
    const live = monitors?.some(
      (m) =>
        m.runs.some((r) => r.status === "running" || r.status === "queued") ||
        (m.status === "active" && m.runs.length === 0) ||
        // a finished first run becomes the baseline a moment after it is marked done
        (m.runs.some((r) => r.status === "done") && !m.baseline_run_id),
    );
    if (!live) return;
    const t = setTimeout(() => void load(), 3000);
    return () => clearTimeout(t);
  }, [monitors, load]);

  const setStatus = async (m: Monitor, status: "paused" | "active") => {
    setBusy(m.id);
    try {
      await api.patch(`/evals/monitors/${m.id}`, { status });
      say(status === "paused" ? "Monitor paused." : "Monitor resumed.");
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the monitor.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section data-testid="online">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2>Monitors</h2>
        {canManage && <Button onClick={() => setCreating(true)}>New monitor</Button>}
      </div>
      <p className="small muted">
        A monitor re-runs a prompt’s eval set on the live version, daily or weekly, within a monthly budget. When scores fall
        below the first run by more than the tolerance, the prompt is flagged and leads are told.
      </p>
      {error ? (
        <p className="err">{error}</p>
      ) : !monitors ? (
        <p className="muted">Loading…</p>
      ) : monitors.length === 0 ? (
        <p className="muted" data-testid="no-monitors">
          No monitors yet.
        </p>
      ) : (
        monitors.map((m) => (
          <MonitorCard key={m.id} m={m} focused={focus === m.id} canManage={canManage} busy={busy === m.id} onStatus={setStatus} />
        ))
      )}
      {creating && (
        <MonitorDialog
          onClose={() => setCreating(false)}
          onCreated={async () => {
            setCreating(false);
            say("Monitor created. Its first run starts now.");
            await load();
          }}
        />
      )}
    </section>
  );
}

function MonitorCard({
  m,
  focused,
  canManage,
  busy,
  onStatus,
}: {
  m: Monitor;
  focused: boolean;
  canManage: boolean;
  busy: boolean;
  onStatus: (m: Monitor, s: "paused" | "active") => void;
}) {
  const spent = Number(m.month_spent_usd);
  const budget = Number(m.monthly_budget_usd);
  const share = budget > 0 ? Math.min(1, spent / budget) : 0;
  const d = m.drift;
  return (
    <div
      className="card pad"
      data-testid="monitor"
      data-monitor={m.id}
      data-status={m.status}
      style={{ marginBottom: 18, outline: focused ? "2px solid var(--stamp)" : undefined }}
    >
      <div className="ll-runhead">
        <span>
          <Link href={`/prompts/${enc(m.prompt_key)}`}>{m.prompt_key}</Link> on {m.model}{" "}
          <span className="small muted">
            · {m.cadence} · tolerance {m.tolerance}
          </span>
        </span>
        <span className="row" style={{ gap: 6 }}>
          {m.drift_at && <Badge tone="bad">drift</Badge>}
          <Badge tone={m.status === "active" ? "stamp" : "flag"}>{STATUS[m.status]}</Badge>
        </span>
      </div>
      <p className="small" data-testid="monitor-budget">
        <span className="ll-meter" style={{ width: 220 }} title={`${Math.round(share * 100)}% of the month’s budget`}>
          <i style={{ width: `${Math.round(share * 100)}%`, background: share >= 1 ? "var(--flag)" : undefined }} />
        </span>
        {usd(m.month_spent_usd)} of {usd(m.monthly_budget_usd)} this month · about {usd(m.run_quote_usd)} a run
      </p>
      {m.status === "waiting_budget" && (
        <p className="hint small">This month’s budget does not cover another run. It runs again next month, or raise the budget.</p>
      )}
      {d && (
        <p className={d.drift ? "err small" : "small muted"} data-testid="monitor-drift">
          {d.drift ? "Drift: " : "No drift: "}mean {d.run_mean?.toFixed(2) ?? "—"} against the baseline’s {d.baseline_mean?.toFixed(2) ?? "—"} on {d.cases}{" "}
          case{d.cases === 1 ? "" : "s"}; the difference is {d.difference?.toFixed(2) ?? "—"} (95% interval {d.interval[0].toFixed(2)} to{" "}
          {d.interval[1].toFixed(2)}).
        </p>
      )}
      <ul className="small" data-testid="monitor-runs">
        {m.runs.length === 0 ? (
          <li className="muted">First run queued.</li>
        ) : (
          m.runs.map((r) => (
            <li key={r.id} data-run={r.id} data-status={r.status}>
              {when(r.created_at)} · {r.status}
              {r.stopped_reason ? ` (${r.stopped_reason})` : ""} · {usd(r.cost_usd)}
              {m.baseline_run_id === r.id && <span className="muted"> · baseline</span>}
            </li>
          ))
        )}
      </ul>
      <p className="small muted">
        Last run {when(m.last_run_at)} · next {m.status === "active" ? when(m.next_run_at) : "when resumed"}
      </p>
      {canManage && (
        <div className="row">
          {m.status === "paused" ? (
            <Button busy={busy} onClick={() => onStatus(m, "active")}>
              Resume
            </Button>
          ) : (
            <Button variant="quiet" busy={busy} onClick={() => onStatus(m, "paused")}>
              Pause
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

function MonitorDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [prompts, setPrompts] = useState<PromptRow[]>([]);
  const [sets, setSets] = useState<EvalSet[]>([]);
  const [projects, setProjects] = useState<{ id: string; title: string }[]>([]);
  const [models, setModels] = useState<CatalogModel[]>([]);
  const [key, setKey] = useState("");
  const [setRef, setSetRef] = useState("");
  const [project, setProject] = useState("");
  const [model, setModel] = useState("");
  const [cadence, setCadence] = useState<"daily" | "weekly">("weekly");
  const [budget, setBudget] = useState("10");
  const [quote, setQuote] = useState<MonitorQuote | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<PromptRow[]>("/prompts").then(setPrompts, () => setPrompts([]));
    api.get<EvalSet[]>("/eval-sets").then(setSets, () => setSets([]));
    api.get<{ id: string; title: string }[]>("/projects").then(
      (ps) => {
        setProjects(ps);
        if (ps.length === 1) setProject(ps[0].id);
      },
      () => setProjects([]),
    );
    api.get<CatalogModel[]>("/models").then(
      (ms) => {
        const usable = ms.filter((m) => m.available && m.kind === "image");
        setModels(usable);
        setModel((cur) => cur || usable[0]?.model_id || "");
      },
      () => setModels([]),
    );
  }, []);

  const forKey = useMemo(() => sets.filter((s) => !s.prompt_key || s.prompt_key === key)
        // this prompt's own sets first, then sets for any prompt
        .sort((x, y) => Number(y.prompt_key === key) - Number(x.prompt_key === key)), [sets, key]);
  useEffect(() => {
    setSetRef(forKey[0]?.id ?? ""); // a new prompt (or the sets arriving) picks that prompt's first set again
  }, [forKey]);

  const body = { prompt_key: key, eval_set: setRef, project_id: project, model, cadence };
  const n = Number(budget);

  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      setQuote(await api.post<MonitorQuote>("/evals/monitors/quote", body));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not quote the monitor.");
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.post<Monitor>("/evals/monitors", { ...body, monthly_budget_usd: n, approve: true });
      onCreated();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create the monitor.");
      setBusy(false);
    }
  };

  const tooSmall = quote != null && Number(quote.run_usd) > n;
  return (
    <Dialog open onClose={onClose} title="New monitor">
      <div data-testid="monitor-dialog" style={{ display: "grid", gap: 12 }}>
        <label>
          Prompt{" "}
          <select aria-label="Prompt" value={key} disabled={!!quote} onChange={(e) => setKey(e.target.value)}>
            <option value="">Choose a prompt</option>
            {prompts.map((p) => (
              <option key={p.key} value={p.key}>
                {p.key}
              </option>
            ))}
          </select>
        </label>
        <label>
          Eval set{" "}
          <select aria-label="Eval set" value={setRef} disabled={!!quote} onChange={(e) => setSetRef(e.target.value)}>
            {forKey.length === 0 && <option value="">No eval set for this prompt</option>}
            {forKey.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {s.cases} case{s.cases === 1 ? "" : "s"}
              </option>
            ))}
          </select>
        </label>
        <label>
          Model{" "}
          <select aria-label="Model" value={model} disabled={!!quote} onChange={(e) => setModel(e.target.value)}>
            {models.length === 0 && <option value="">No picture model is set up</option>}
            {models.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Charge to project{" "}
          <select aria-label="Project" value={project} disabled={!!quote} onChange={(e) => setProject(e.target.value)}>
            <option value="">Choose a project</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="row" style={{ border: 0, padding: 0, gap: 14 }} disabled={!!quote}>
          <legend className="small">How often</legend>
          {(["weekly", "daily"] as const).map((c) => (
            <label key={c} className="small">
              <input type="radio" name="cadence" checked={cadence === c} onChange={() => setCadence(c)} /> {c}
            </label>
          ))}
        </fieldset>
        <label>
          Monthly budget (USD){" "}
          <input aria-label="Monthly budget" type="number" min="0" step="1" value={budget} onChange={(e) => setBudget(e.target.value)} style={{ width: 90 }} />
        </label>
        {quote && (
          <div className="nums" data-testid="monitor-quote">
            <div>
              <b>{quote.cases}</b>
              <span>cases a run</span>
            </div>
            <div>
              <b data-testid="monitor-quote-run">{usd(quote.run_usd)}</b>
              <span>a run, AI judge included</span>
            </div>
            <div>
              <b>{quote.runs_per_month}</b>
              <span>runs a month ({quote.cadence})</span>
            </div>
            <div>
              <b data-testid="monitor-quote-month">{usd(quote.month_usd)}</b>
              <span>a month at most</span>
            </div>
          </div>
        )}
        {quote && quote.warnings.length > 0 && (
          <p className="err small">This model has licence warnings; monitors run only on models without them. Choose another model.</p>
        )}
        {tooSmall && <p className="err small">One run costs more than this budget.</p>}
        {quote && !tooSmall && Number(quote.month_usd) > n && (
          <p className="hint small">
            The budget covers about {Math.floor(n / Math.max(Number(quote.run_usd), 0.0001))} of {quote.runs_per_month} runs a month; the rest wait for next month.
          </p>
        )}
        {error && (
          <p className="err" role="alert" data-testid="monitor-error">
            {error}
          </p>
        )}
        <div className="row">
          {!quote ? (
            <Button variant="primary" busy={busy} disabled={!key || !setRef || !project || !model} onClick={ask}>
              Get a quote
            </Button>
          ) : (
            <>
              <Button variant="primary" busy={busy} disabled={tooSmall || quote.warnings.length > 0 || !(n > 0)} onClick={create}>
                {`Approve up to ${usd(n)} a month and create`}
              </Button>
              <Button variant="quiet" onClick={() => setQuote(null)}>
                Change
              </Button>
            </>
          )}
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
