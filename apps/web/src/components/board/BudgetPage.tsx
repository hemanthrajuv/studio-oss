// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import type { Budget, BudgetHistoryEntry, BudgetRow } from "@/lib/api/board";
import { hours, money, pid, when } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";
import { useProject } from "./ProjectShell";

function pct(n: number | null) {
  return n === null || n === undefined ? "—" : `${Math.round(n)}%`;
}

function Row({ r, other }: { r: BudgetRow; other?: boolean }) {
  const over = (r.percent_usd ?? 0) >= 100 || (r.percent_gpu_hours ?? 0) >= 100;
  return (
    <tr className={over ? "over" : undefined} data-testid="budget-row" data-stage={r.stage_id ?? (other ? "other" : "project")}>
      <th scope="row" style={{ fontWeight: r.stage_id ? 400 : 600 }}>
        {r.name}
      </th>
      <td className="num">{money(r.planned_usd)}</td>
      <td className="num">{money(r.spent_usd)}</td>
      <td className="num">{money(r.remaining_usd)}</td>
      <td className="num">{pct(r.percent_usd)}</td>
      <td className="num">{hours(r.planned_gpu_hours)}</td>
      <td className="num">{hours(r.spent_gpu_hours)}</td>
      <td className="num">{pct(r.percent_gpu_hours)}</td>
    </tr>
  );
}

/** Planned credits and GPU hours per project and stage against what the usage ledger says was spent. */
export function BudgetPage() {
  const { project, stages } = useProject();
  const canEdit = useCan("budget.edit", project.id);
  const say = useToast();
  const id = useId();
  const [budget, setBudget] = useState<Budget | null>(null);
  const [history, setHistory] = useState<BudgetHistoryEntry[]>([]);
  const [denied, setDenied] = useState(false);
  const [scope, setScope] = useState("");
  const [usd, setUsd] = useState("");
  const [gpu, setGpu] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const base = `/projects/${pid(project.id)}/budget`;

  const load = useCallback(async () => {
    try {
      const [b, h] = await Promise.all([api.get<Budget>(base), api.get<BudgetHistoryEntry[]>(`${base}/history`)]);
      setBudget(b);
      setHistory(h);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setDenied(true);
      else say(e instanceof Error ? e.message : "Could not load the budget.", { bad: true });
    }
  }, [base, say]);

  useEffect(() => {
    void load();
  }, [load]);

  // Prefill the form with the current numbers of the chosen scope.
  useEffect(() => {
    if (!budget) return;
    const r = scope ? budget.stages.find((s) => s.stage_id === scope) : budget.project;
    setUsd(r?.planned_usd != null ? String(r.planned_usd) : "");
    setGpu(r?.planned_gpu_hours != null ? String(r.planned_gpu_hours) : "");
  }, [scope, budget]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    const n = (v: string) => (v.trim() === "" ? null : Number(v));
    if ([usd, gpu].some((v) => v.trim() !== "" && !(Number(v) >= 0))) {
      setError("Use a positive number, or leave it empty.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setBudget(await api.put<Budget>(base, { stage_id: scope || null, credits_usd: n(usd), gpu_hours: n(gpu) }));
      setHistory(await api.get<BudgetHistoryEntry[]>(`${base}/history`));
      say("Budget saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the budget.");
    } finally {
      setBusy(false);
    }
  };

  if (denied)
    return (
      <div className="wide blank">
        <p>Budgets are visible to owners, producers and directors.</p>
      </div>
    );
  if (!budget) return <div className="wide" aria-busy="true" />;

  return (
    <div className="wide">
      <h2 className="sec">Budget</h2>
      <p className="lede2">Planned credits (USD) and GPU hours, against real spend from the usage ledger. You are warned at 80% and at 100%.</p>
      <div className="two">
        <Card title="Planned against spent">
          <table className="ledger" data-testid="budget">
            <thead>
              <tr>
                <th>Scope</th>
                <th className="num">Planned</th>
                <th className="num">Spent</th>
                <th className="num">Left</th>
                <th className="num">Used</th>
                <th className="num">GPU planned</th>
                <th className="num">GPU used</th>
                <th className="num">%</th>
              </tr>
            </thead>
            <tbody>
              <Row r={budget.project} />
              {budget.stages.map((r) => (
                <Row key={r.stage_id} r={r} />
              ))}
              {budget.other && <Row r={budget.other} other />}
            </tbody>
          </table>
          {budget.project.set_by_name && (
            <p className="hint" style={{ marginTop: 12 }}>
              Project budget set by {budget.project.set_by_name}, {when(budget.project.set_at)}.
            </p>
          )}
        </Card>
        <aside className="margin">
          {canEdit && (
            <section>
              <h4>Set a budget</h4>
              <form onSubmit={save} noValidate>
                <Field label="For" htmlFor={`${id}-scope`}>
                  <select id={`${id}-scope`} value={scope} onChange={(e) => setScope(e.target.value)}>
                    <option value="">Whole project</option>
                    {(stages ?? []).map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Credits (USD)" htmlFor={`${id}-usd`}>
                  <Input id={`${id}-usd`} inputMode="decimal" value={usd} onChange={(e) => setUsd(e.target.value)} />
                </Field>
                <Field label="GPU hours" htmlFor={`${id}-gpu`} error={error}>
                  <Input id={`${id}-gpu`} inputMode="decimal" value={gpu} onChange={(e) => setGpu(e.target.value)} />
                </Field>
                <Button type="submit" variant="primary" busy={busy}>
                  Save budget
                </Button>
              </form>
            </section>
          )}
          <section>
            <h4>History</h4>
            {history.length === 0 ? (
              <p className="hint">No budget set yet.</p>
            ) : (
              <ul className="feed" data-testid="budget-history">
                {history.map((h) => (
                  <li key={h.id}>
                    <span>
                      {h.stage_name ?? "Project"}: {money(h.credits_usd)}
                      {h.gpu_hours != null ? `, ${hours(h.gpu_hours)}` : ""} · {h.set_by_name ?? "someone"}
                    </span>
                    <small>{when(h.set_at)}</small>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
