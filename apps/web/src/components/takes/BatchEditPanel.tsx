// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./takes.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { MediaImg } from "@/components/generation/MediaImg";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type Keyframe, type Quote } from "@/lib/api/generation";
import { OPEN, useMediaUrl, type BatchEdit, type BatchQuoted } from "./api";

const label = (k: { tier: string; n: number }) => `${k.tier === "final" ? "Final" : "Draft"} ${k.n}`;

/**
 * Keyframe strip → batch edit: pick one or more keyframes, give one instruction, quote it, and after a
 * yes one edit runs per picture. Each edit is a new keyframe made from its original (kept), shown before
 * and after; a failed item shows its error and can be retried alone. One picked keyframe is "edit
 * instead of re-render".
 */
export function BatchEditPanel({
  projectId,
  keyframes,
  viewId,
  canRun,
  onChanged,
}: {
  projectId: string;
  keyframes: Keyframe[];
  viewId: string | null;
  canRun: boolean;
  onChanged: () => Promise<unknown> | void;
}) {
  const say = useToast();
  const [picked, setPicked] = useState<string[]>([]);
  const [instruction, setInstruction] = useState("");
  const [batch, setBatch] = useState<BatchEdit | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const ready = keyframes.filter((k) => k.state === "ready" && k.media_id);

  const seq = useRef(0);
  const loadBatch = useCallback(async (id: string) => {
    const n = ++seq.current;
    const b = await api.get<BatchEdit>(`/batch-edits/${encodeURIComponent(id)}`);
    if (n === seq.current) setBatch(b);
    return b;
  }, []);

  const open = !!batch?.items.some((i) => !i.edit || OPEN.has(i.edit.state));
  const batchId = batch?.id;
  useEffect(() => {
    if (!open || !batchId) return;
    const t = setInterval(async () => {
      try {
        const b = await loadBatch(batchId);
        if (!b.items.some((i) => !i.edit || OPEN.has(i.edit.state))) void onChanged();
      } catch {
        /* keep trying */
      }
    }, 1500);
    return () => clearInterval(t);
  }, [open, batchId, loadBatch, onChanged]);

  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };

  const toggle = (id: string) => setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));

  const quoteBatch = async () => {
    setBusy("quote");
    try {
      const r = await api.post<BatchQuoted>(`/projects/${encodeURIComponent(projectId)}/batch-edits/quote`, {
        keyframe_ids: picked,
        instruction: instruction.trim(),
        via: "app",
      });
      setBatch(r.batch);
      if (r.started) {
        say(`${r.batch.item_count} edit${r.batch.item_count === 1 ? "" : "s"} queued.`);
        await loadBatch(r.batch.id);
      } else setQuote(r.quote);
    } catch (e) {
      fail(e, "Could not quote the edit.");
    } finally {
      setBusy(null);
    }
  };

  const retry = async (editId: string) => {
    if (!batch) return;
    setBusy(`retry:${editId}`);
    try {
      const r = await api.post<BatchQuoted>(`/batch-edits/${batch.id}/retry/quote`, { keyframe_id: editId, via: "app" });
      if (r.started) {
        say("Retrying that one.");
        await loadBatch(batch.id);
      } else setQuote(r.quote);
    } catch (e) {
      fail(e, "Could not retry it.");
    } finally {
      setBusy(null);
    }
  };

  const view = keyframes.find((k) => k.id === viewId) ?? null;
  const parent = view?.relation === "edit" && view.parent_id ? keyframes.find((k) => k.id === view.parent_id) : null;

  return (
    <>
      {view && parent && view.media_id && parent.media_id && (
        <section className="ws-panel" aria-label="Before and after">
          <h3>Before and after</h3>
          <BeforeAfter before={parent.media_id} after={view.media_id} beforeLabel={label(parent)} afterLabel={`${label(view)} (edit)`} />
        </section>
      )}
      {canRun && ready.length > 0 && (
        <section className="ws-panel" aria-label="Edit">
          <h3>Edit instead of re-render</h3>
          <p className="hint small">Pick the keyframes to change. Each keeps its original; only what you name changes.</p>
          <div className="batch-pick" role="group" aria-label="Keyframes to edit">
            {ready.map((k) => (
              <label key={k.id}>
                <MediaImg id={k.media_id} alt="" />
                <span>
                  <input type="checkbox" checked={picked.includes(k.id)} onChange={() => toggle(k.id)} aria-label={`Edit ${label(k)}`} /> {label(k)}
                  {k.relation === "edit" ? " (edit)" : ""}
                </span>
              </label>
            ))}
          </div>
          {picked.length > 0 && (
            <div className="batch-bar" data-testid="batch-bar">
              <b>{picked.length} picked</b>
              <input type="text" aria-label="Edit instruction" placeholder="add the Viola logo on the jacket's left chest" value={instruction} onChange={(e) => setInstruction(e.target.value)} />
              <Button variant="primary" busy={busy === "quote"} disabled={!instruction.trim()} onClick={() => void quoteBatch()}>
                Get quote
              </Button>
              <Button variant="quiet" onClick={() => setPicked([])}>
                Clear
              </Button>
            </div>
          )}
          {batch && (
            <div data-testid="batch-result" style={{ marginTop: 14 }}>
              <p className="small">
                &ldquo;{batch.instruction}&rdquo; · {batch.done} of {batch.item_count} done{batch.failed ? ` · ${batch.failed} failed` : ""}
              </p>
              <p className="small muted" title="The edit prompt as sent">
                Sent: {batch.prompt_sent}
              </p>
              <ul className="batch-items">
                {batch.items.map((i) => (
                  <li key={i.original.id} data-testid="batch-item" data-state={i.edit?.state ?? "waiting"}>
                    {i.edit?.state === "ready" && i.original.media_id && i.edit.media_id ? (
                      <BeforeAfter before={i.original.media_id} after={i.edit.media_id} beforeLabel={label(i.original)} afterLabel="edit" />
                    ) : (
                      <div className="before-after">
                        {i.original.media_id && <MediaImg id={i.original.media_id} alt={label(i.original)} />}
                      </div>
                    )}
                    <div className="row small" style={{ marginTop: 4 }}>
                      {label(i.original)} → <Badge tone={i.edit?.state === "ready" ? "stamp" : i.edit?.state === "failed" ? "bad" : "neutral"}>{i.edit?.state ?? "waiting for a yes"}</Badge>
                      {i.edit?.state === "failed" && (
                        <Button size="small" variant="quiet" busy={busy === `retry:${i.edit.id}`} onClick={() => void retry(i.edit!.id)}>
                          Retry this one
                        </Button>
                      )}
                    </div>
                    {i.edit?.state === "failed" && i.edit.error && <span className="err small">{i.edit.error}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={async (r) => {
          setQuote(null);
          setPicked([]);
          setInstruction("");
          say(r.job_ids.length === 1 ? "Edit running." : `${r.job_ids.length} edits queued.`);
          if (batch) await loadBatch(batch.id);
          await onChanged();
        }}
      />
    </>
  );
}

/** Two pictures over each other with a slider: drag to reveal the edit over the original. */
export function BeforeAfter({ before, after, beforeLabel, afterLabel }: { before: string; after: string; beforeLabel: string; afterLabel: string }) {
  const a = useMediaUrl(before);
  const b = useMediaUrl(after);
  const [cut, setCut] = useState(50);
  return (
    <div className="before-after" style={{ ["--cut" as string]: `${cut}%` }} data-testid="before-after">
      {/* eslint-disable-next-line @next/next/no-img-element -- signed same-origin media */}
      {a && <img src={a} alt={`Before: ${beforeLabel}`} />}
      {/* eslint-disable-next-line @next/next/no-img-element -- signed same-origin media */}
      {b && <img className="after" src={b} alt={`After: ${afterLabel}`} />}
      <span className="line" />
      <span className="lbl l">BEFORE</span>
      <span className="lbl r">AFTER</span>
      <input type="range" min={0} max={100} value={cut} aria-label={`Compare ${beforeLabel} with ${afterLabel}`} onChange={(e) => setCut(Number(e.target.value))} />
    </div>
  );
}
