// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { api, ApiError } from "@/lib/api/client";
import {
  gpuTime,
  money,
  refusal,
  type Quote,
  type QuoteAccepted,
  type QuoteBudget,
  type QuoteItem,
  type QuoteWarning,
} from "@/lib/api/generation";

export interface QuoteDialogProps {
  quote: Quote | null;
  onClose: () => void;
  /** The quote was accepted and its jobs queued. */
  onAccepted: (accepted: QuoteAccepted) => void;
}

/**
 * The yes before spend: what will run, the total, GPU time, licence warnings to acknowledge and the
 * budget left. A refused yes (expired, price rose) swaps in the fresh quote the API wrote.
 */
export function QuoteDialog({ quote: initial, onClose, onAccepted }: QuoteDialogProps) {
  const [quote, setQuote] = useState<Quote | null>(initial);
  const [acked, setAcked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setQuote(initial);
    setAcked(new Set());
    setNote(null);
    setError(null);
  }, [initial]);

  if (!quote) return null;

  const items = (quote.items ?? []) as unknown as QuoteItem[];
  const warnings = (quote.warnings ?? []) as unknown as QuoteWarning[];
  const budget = quote.budget as unknown as QuoteBudget | null;
  const allAcked = warnings.every((w) => acked.has(w.key));
  const paid = Number(quote.total_usd) > 0;

  const accept = async () => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const r = await api.post<QuoteAccepted>(`/quotes/${quote.id}/accept`, { acknowledged: [...acked], via: "app" });
      onAccepted(r);
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      const fresh = typeof r.new_quote_id === "string" ? r.new_quote_id : null;
      if (fresh) {
        setQuote(await api.get<Quote>(`/quotes/${fresh}`));
        setAcked(new Set());
        setNote(r.message ?? "Here is a fresh quote.");
      } else {
        setError(r.message ?? (e instanceof Error ? e.message : "The quote was not accepted."));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={onClose} title="Quote">
      <div data-testid="quote-dialog">
        {note && (
          <p className="quote-warn" role="status">
            {note}
          </p>
        )}
        <table className="quote-items">
          <tbody>
            {items.map((it) => (
              <tr key={`${it.model_id}:${it.operation}`}>
                <td>
                  {it.count} × {it.operation.replace(".", " ")}
                  <div className="small muted mono">{it.model_id}</div>
                </td>
                <td className="num">{money(it.amount_usd)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td>Total</td>
              <td className="num" data-testid="quote-total">
                {money(quote.total_usd)}
              </td>
            </tr>
          </tfoot>
        </table>
        <p className="small muted">
          GPU time {gpuTime(quote.gpu_seconds)} · valid until {new Date(quote.expires_at).toLocaleTimeString()}
        </p>
        {budget && (
          <p className="small" data-testid="quote-budget">
            {budget.set ? (
              <>
                Budget left:{" "}
                {budget.remaining_usd !== null && <b>{money(budget.remaining_usd)}</b>}
                {budget.remaining_gpu_hours !== null && <> · {budget.remaining_gpu_hours.toFixed(1)} GPU h</>}
                {budget.reserved_usd > 0 && <> ({money(budget.reserved_usd)} held for runs under way)</>}
                {budget.would_exceed && (
                  <>
                    {" "}
                    <Badge tone="bad">over budget</Badge>
                  </>
                )}
              </>
            ) : (
              budget.message
            )}
          </p>
        )}
        {warnings.map((w) => (
          <div className="quote-warn" key={w.key}>
            {w.message}
            <label>
              <input
                type="checkbox"
                checked={acked.has(w.key)}
                onChange={(e) =>
                  setAcked((s) => {
                    const n = new Set(s);
                    if (e.target.checked) n.add(w.key);
                    else n.delete(w.key);
                    return n;
                  })
                }
              />
              I understand; run it anyway.
            </label>
          </div>
        ))}
        {quote.state !== "open" ? (
          <p className="small">This quote is {quote.state}.</p>
        ) : !quote.can_accept ? (
          <p className="hint" role="note">
            {quote.message ?? "Someone with spending rights needs to accept this quote."}
          </p>
        ) : null}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          {quote.state === "open" && quote.can_accept && (
            <Button variant="primary" busy={busy} disabled={!allAcked} onClick={() => void accept()}>
              {paid ? `Run for ${money(quote.total_usd)}` : "Run"}
            </Button>
          )}
          <Button variant="quiet" onClick={onClose}>
            {quote.state === "open" ? "Not now" : "Close"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
