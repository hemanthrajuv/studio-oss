// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// workflows 4.7: "Run a workflow" on the board. Template and version, mode, rounds cap; the quote table
// (per paid step, at the round cap) and a budget with a yes when any step can spend. The run pins the version.

import "@/components/board/board.css"; // .ledger
import "@/components/generation/generation.css"; // .checks
import { useRouter } from "next/navigation";
import { useEffect, useId, useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { ApiError } from "@/lib/api/client";
import { money } from "@/lib/api/generation";
import { workflows, type RunQuote, type Template, type TemplateDetail } from "@/lib/workflows/api";

export function RunDialog({ projectId, open, onClose }: { projectId: string; open: boolean; onClose: () => void }) {
  const id = useId();
  const router = useRouter();
  const [list, setList] = useState<Template[]>([]);
  const [tid, setTid] = useState("");
  const [detail, setDetail] = useState<TemplateDetail | null>(null);
  const [version, setVersion] = useState(0);
  const [mode, setMode] = useState<"draft" | "reviewed">("reviewed");
  const [rounds, setRounds] = useState(3);
  const [quote, setQuote] = useState<RunQuote | null>(null);
  const [budget, setBudget] = useState("");
  const [yes, setYes] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    workflows.templates().then((ts) => {
      setList(ts);
      setTid((cur) => cur || ts[0]?.id || "");
    }, () => setList([]));
  }, [open]);

  useEffect(() => {
    if (!tid) return;
    workflows.template(tid).then((d) => {
      setDetail(d);
      setVersion(d.latest_version);
      setRounds(d.versions.find((v) => v.version === d.latest_version)?.definition.defaults?.max_rounds ?? 3);
    }, () => setDetail(null));
  }, [tid]);

  useEffect(() => {
    if (!open || !tid || !version) return;
    setQuote(null);
    setYes(false);
    workflows.quote(projectId, tid, version, rounds).then(
      (q) => {
        setQuote(q);
        setBudget((b) => b || (q.total_usd ? q.total_usd.toFixed(2) : "0"));
      },
      (e) => setError(e instanceof Error ? e.message : "Could not quote the run."),
    );
  }, [open, projectId, tid, version, rounds]);

  const start = async () => {
    if (!quote) return;
    setBusy(true);
    setError(null);
    try {
      const run = await workflows.start(projectId, {
        template_id: tid,
        version,
        mode,
        max_rounds: rounds,
        budget_usd: quote.paid ? Number(budget || 0) : 0,
        accept_quote: quote.paid ? yes : false,
      });
      router.push(`/p/${projectId}/runs/${run.id}`);
    } catch (e) {
      setError(e instanceof ApiError || e instanceof Error ? e.message : "Could not start the run.");
      setBusy(false);
    }
  };

  const paid = quote?.lines.filter((l) => l.paid) ?? [];
  const budgetLow = quote?.paid && Number(budget || 0) < quote.total_usd;
  return (
    <Dialog open={open} onClose={onClose} title="Run a workflow">
      <div data-testid="run-dialog">
        <Field label="Workflow" htmlFor={`${id}-t`}>
          <select id={`${id}-t`} className="input" value={tid} onChange={(e) => setTid(e.target.value)}>
            {list.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </Field>
        {detail && detail.versions.length > 1 && (
          <Field label="Version" htmlFor={`${id}-v`}>
            <select id={`${id}-v`} className="input" value={version} onChange={(e) => setVersion(Number(e.target.value))}>
              {[...detail.versions].reverse().map((v) => (
                <option key={v.version} value={v.version}>
                  v{v.version}
                  {v.note ? ` · ${v.note}` : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        <fieldset className="field">
          <legend className="label">Mode</legend>
          <ul className="checks">
            <li>
              <label className="row">
                <input type="radio" name={`${id}-mode`} checked={mode === "reviewed"} onChange={() => setMode("reviewed")} />
                Reviewed
              </label>
              <span className="small muted">Waits for a person at each gate; the judge only advises.</span>
            </li>
            <li>
              <label className="row">
                <input type="radio" name={`${id}-mode`} checked={mode === "draft"} onChange={() => setMode("draft")} />
                Draft
              </label>
              <span className="small muted">The judge sends weak work back for another round; a gate with no rubric still waits for a person.</span>
            </li>
          </ul>
        </fieldset>
        <Field label="Rounds per step, at most" htmlFor={`${id}-r`}>
          <Input id={`${id}-r`} type="number" min={1} max={10} value={rounds} onChange={(e) => setRounds(Math.max(1, Number(e.target.value) || 1))} style={{ width: 90 }} />
        </Field>

        {quote === null ? (
          <p className="muted">Quoting…</p>
        ) : quote.paid ? (
          <>
            <table className="ledger" data-testid="run-quote">
              <thead>
                <tr>
                  <th>Paid step</th>
                  <th className="num">Per round</th>
                  <th className="num">Rounds</th>
                  <th className="num">At most</th>
                </tr>
              </thead>
              <tbody>
                {paid.map((l) => (
                  <tr key={l.step} data-step={l.step}>
                    <td>{l.step}</td>
                    <td className="num">{money(l.per_round_usd)}</td>
                    <td className="num">{l.rounds}</td>
                    <td className="num">{money(l.max_usd)}</td>
                  </tr>
                ))}
                <tr>
                  <td>
                    <b>Total at the round cap</b>
                  </td>
                  <td />
                  <td />
                  <td className="num" data-testid="quote-total">
                    <b>{money(quote.total_usd)}</b>
                  </td>
                </tr>
              </tbody>
            </table>
            <Field
              label="Budget for this run (USD)"
              htmlFor={`${id}-b`}
              hint={budgetLow ? "Less than the quote: the run pauses when the next paid step would pass it." : "Spend never passes it; the run pauses and asks first."}
            >
              <Input id={`${id}-b`} type="number" min={0} step={0.01} value={budget} onChange={(e) => setBudget(e.target.value)} style={{ width: 120 }} />
            </Field>
            <label className="row">
              <input type="checkbox" checked={yes} onChange={(e) => setYes(e.target.checked)} />
              Yes, spend up to {money(Number(budget || 0))} on this run
            </label>
          </>
        ) : (
          <p className="small muted" data-testid="run-free">
            No step in this workflow spends money.
          </p>
        )}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="dialog-actions">
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" busy={busy} disabled={!quote || (quote.paid && !yes)} onClick={() => void start()}>
            Start the run
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
