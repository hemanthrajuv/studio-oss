// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// edit-and-delivery 8.3: the Upscale… dialog (clips, factor, upscaler, quote with GPU time or cost, the yes) and
// the inspector's original/upscaled switch. API by ed1 (8.2): POST /timelines/{id}/upscale/quote writes a quote
// and one row per clip, and queues a render job that bakes each clip's grade into the upscaler's input; the yes
// (POST /timelines/{id}/upscale) is refused with input_not_ready until those inputs exist, so the dialog waits
// for them. A finished upscale is a new take version; the timeline changes only through POST /upscales/{id}/use.

import { useCallback, useEffect, useState } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { api, ApiError } from "@/lib/api/client";
import type { Clip, TimelineOut } from "@/lib/api/edit";
import { gpuTime, money, refusal, type Quote, type QuoteItem, type QuoteWarning } from "@/lib/api/generation";
import type { components } from "@/lib/api/schema";

export type Upscale = components["schemas"]["UpscaleOut"];
type Model = components["schemas"]["ModelOut"];

const STATE_TONE: Record<string, BadgeTone> = { ready: "stamp", failed: "bad", running: "neutral", quoted: "flag" };

/** The timeline's upscales, newest first, refreshed every 1.5 s while one is waiting or running. */
export function useUpscales(timelineId: string | null) {
  const [ups, setUps] = useState<Upscale[]>([]);
  const load = useCallback(async () => {
    if (!timelineId) return;
    setUps(await api.get<Upscale[]>(`/timelines/${timelineId}/upscales`).catch(() => []));
  }, [timelineId]);
  useEffect(() => {
    void load();
  }, [load]);
  const busy = ups.some((u) => u.state === "running" || (u.state === "quoted" && !u.input_ready));
  useEffect(() => {
    if (!busy) return;
    const h = setInterval(() => void load(), 1500);
    return () => clearInterval(h);
  }, [busy, load]);
  return { ups, reload: load };
}

interface DialogProps {
  open: boolean;
  timeline: TimelineOut;
  clips: Clip[];
  selected: string | null;
  onClose: () => void;
  onStarted: (n: number) => void;
}

export function UpscaleDialog({ open, timeline, clips, selected, onClose, onStarted }: DialogProps) {
  const [models, setModels] = useState<Model[] | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [factor, setFactor] = useState(2);
  const [model, setModel] = useState("");
  const [quote, setQuote] = useState<Quote | null>(null);
  const [rows, setRows] = useState<Upscale[]>([]);
  const [acked, setAcked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setChosen(new Set(selected && clips.some((c) => c.id === selected) ? [selected] : []));
    setQuote(null);
    setRows([]);
    setAcked(new Set());
    setError(null);
    api
      .get<Model[]>("/models")
      .then((ms) => {
        const ups = ms.filter((m) => m.operations.includes("video.upscale"));
        setModels(ups);
        setModel((cur) => cur || ups.find((m) => m.available)?.model_id || "");
      })
      .catch(() => setModels([]));
  }, [open, selected, clips]);

  // the inputs are baked by a render job after the quote: wait for them before the yes
  const waiting = rows.length > 0 && rows.some((r) => !r.input_ready);
  useEffect(() => {
    if (!waiting) return;
    const h = setInterval(async () => {
      const all = await api.get<Upscale[]>(`/timelines/${timeline.id}/upscales`).catch(() => null);
      if (all) setRows((rs) => rs.map((r) => all.find((a) => a.id === r.id) ?? r));
    }, 1000);
    return () => clearInterval(h);
  }, [waiting, timeline.id]);

  const close = async () => {
    if (quote?.state === "open") {
      await api.post(`/timelines/${timeline.id}/upscale`, { quote_id: quote.id, accept: false }).catch(() => undefined);
    }
    onClose();
  };

  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ quote: Quote; upscales: Upscale[] }>(`/timelines/${timeline.id}/upscale/quote`, {
        clips: clips.filter((c) => chosen.has(c.id)).map((c) => c.id),
        factor,
        model_id: model,
        base_version: timeline.version,
      });
      setQuote(r.quote);
      setRows(r.upscales);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not quote the upscale.");
    } finally {
      setBusy(false);
    }
  };

  const yes = async () => {
    if (!quote) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<Upscale[]>(`/timelines/${timeline.id}/upscale`, { quote_id: quote.id, accept: true, acknowledged: [...acked] });
      onStarted(r.length);
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      setError(r.message ?? (e instanceof Error ? e.message : "The upscale did not start."));
    } finally {
      setBusy(false);
    }
  };

  if (!open) return null;
  const items = (quote?.items ?? []) as unknown as QuoteItem[];
  const warnings = (quote?.warnings ?? []) as unknown as QuoteWarning[];
  const m = models?.find((x) => x.model_id === model);

  return (
    <Dialog open onClose={() => void close()} title="Upscale clips">
      <div data-testid="upscale-dialog">
        {!quote ? (
          <>
            <p className="small muted">
              The upscaled clip becomes a new version of its take, with the clip&rsquo;s grade baked in. The cut keeps the original until you switch it in the
              inspector.
            </p>
            <fieldset className="field">
              <legend className="label">Clips</legend>
              {clips.length === 0 && <p className="small muted">No picture clips from takes.</p>}
              <ul className="checks" data-testid="upscale-clips">
                {clips.map((c) => (
                  <li key={c.id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={chosen.has(c.id)}
                        onChange={(e) =>
                          setChosen((s) => {
                            const n = new Set(s);
                            if (e.target.checked) n.add(c.id);
                            else n.delete(c.id);
                            return n;
                          })
                        }
                      />{" "}
                      {c.id}
                    </label>
                  </li>
                ))}
              </ul>
            </fieldset>
            <div className="row">
              <label className="field">
                <span className="label">Factor</span>
                <select className="input" value={factor} onChange={(e) => setFactor(Number(e.target.value))}>
                  {[2, 3, 4].map((f) => (
                    <option key={f} value={f}>
                      {f}×
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="label">Upscaler</span>
                <select className="input" value={model} onChange={(e) => setModel(e.target.value)}>
                  {(models ?? []).map((x) => (
                    <option key={x.model_id} value={x.model_id} disabled={!x.available}>
                      {x.label} · {x.provider_label}
                      {x.available ? "" : ` (${x.reason ?? "unavailable"})`}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {models && models.length === 0 && <p className="hint">No upscaler is set up. Add one in Settings → Models.</p>}
            {m && <p className="small muted">{m.price_basis}</p>}
          </>
        ) : (
          <>
            <table className="quote-items">
              <tbody>
                {items.map((it) => (
                  <tr key={`${it.model_id}:${it.operation}`}>
                    <td>
                      {it.count} × {it.operation.replace(".", " ")} at {factor}×<div className="small muted mono">{it.model_id}</div>
                    </td>
                    <td className="num">{money(it.amount_usd)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td>Total</td>
                  <td className="num" data-testid="upscale-total">
                    {money(quote.total_usd)}
                  </td>
                </tr>
              </tfoot>
            </table>
            <p className="small muted" data-testid="upscale-gpu">
              GPU time {gpuTime(quote.gpu_seconds)} · valid until {new Date(quote.expires_at).toLocaleTimeString()}
            </p>
            <ul className="checks" data-testid="upscale-rows">
              {rows.map((r) => (
                <li key={r.id} data-clip={r.clip_id} data-ready={r.input_ready ? "yes" : "no"}>
                  {r.clip_id} <span className="muted small">{r.input_ready ? "input ready" : "preparing the graded input…"}</span>
                </li>
              ))}
            </ul>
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
            {!quote.can_accept && (
              <p className="hint" role="note">
                {quote.message ?? "Someone with spending rights needs to accept this quote."}
              </p>
            )}
          </>
        )}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          {!quote ? (
            <Button variant="primary" busy={busy} disabled={!chosen.size || !model} onClick={() => void ask()}>
              Get a quote
            </Button>
          ) : (
            quote.can_accept && (
              <Button variant="primary" busy={busy} disabled={waiting || !warnings.every((w) => acked.has(w.key))} onClick={() => void yes()}>
                {waiting ? "Preparing…" : Number(quote.total_usd) > 0 ? `Upscale for ${money(quote.total_usd)}` : "Upscale"}
              </Button>
            )
          )}
          <Button variant="quiet" onClick={() => void close()}>
            {quote ? "Not now" : "Cancel"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/** The inspector's line for a clip with upscales: its state, and the switch between original and upscaled. */
export function UpscaleSwitch({ clip, ups, canEdit, onUse }: { clip: Clip; ups: Upscale[]; canEdit: boolean; onUse: (u: Upscale, use: "upscaled" | "original") => void }) {
  const mine = ups.filter((u) => u.clip_id === clip.id && u.state !== "cancelled");
  if (!mine.length) return null;
  const latest = mine[0];
  const done = mine.find((u) => u.state === "ready" && u.result_take_id);
  const s = clip.source;
  const usingUpscaled = !!done && s.type === "take" && s.take_id === done.result_take_id;
  return (
    <div data-testid="inspector-upscale" data-using={usingUpscaled ? "upscaled" : "original"}>
      <dt>Upscale</dt>
      <dd>
        <Badge tone={STATE_TONE[latest.state]}>{latest.state}</Badge> {latest.factor}× · {latest.model_id}
        {latest.error && <span className="err small"> {latest.error}</span>}
      </dd>
      {done && (
        <dd>
          <div className="seg" role="group" aria-label="Picture source">
            <button type="button" aria-pressed={!usingUpscaled} disabled={!canEdit || !usingUpscaled} onClick={() => onUse(done, "original")}>
              Original
            </button>
            <button type="button" aria-pressed={usingUpscaled} disabled={!canEdit || usingUpscaled} onClick={() => onUse(done, "upscaled")}>
              Upscaled
            </button>
          </div>
        </dd>
      )}
    </div>
  );
}
