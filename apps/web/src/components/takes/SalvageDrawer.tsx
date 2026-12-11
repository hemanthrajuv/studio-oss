// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type Quote, type QuoteStarted } from "@/lib/api/generation";
import { secs, type SalvageMenu, type SalvageRung, type SalvageStarted, type VideoTake } from "./api";

/**
 * Salvage: the cheaper fixes for a take in the ladder's order (an installed salvage-ladder pack's, or
 * the built-in one), each with its cost, the reason flip is blocked when it would break continuity, and
 * where the order came from. Free rungs run at once; paid rungs go through a quote.
 */
export function SalvageDrawer({
  take,
  canEdit,
  canRun,
  playhead,
  onClose,
  onMade,
  onQuote,
}: {
  take: VideoTake;
  canEdit: boolean;
  canRun: boolean;
  /** The time the take's player is at, offered as the re-seed frame and retrim bounds. */
  playhead: number;
  onClose: () => void;
  onMade: (takeId: string) => void;
  onQuote: (q: Quote) => void;
}) {
  const say = useToast();
  const [menu, setMenu] = useState<SalvageMenu | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const d = take.duration_s ?? 0;
  const [trim, setTrim] = useState({ in_s: 0, out_s: d });
  const [punch, setPunch] = useState({ scale: 1.3, cx: 0.5, cy: 0.5 });
  const [insert, setInsert] = useState({ in_s: 0, out_s: d, action: "" });
  const [reseedAt, setReseedAt] = useState(() => Math.round(playhead * 100) / 100);

  useEffect(() => {
    let live = true;
    setMenu(null);
    setErr(null);
    api.get<SalvageMenu>(`/takes/${take.id}/salvage`).then(
      (m) => live && setMenu(m),
      (e) => live && setErr(e instanceof Error ? e.message : "Could not load the salvage options."),
    );
    return () => {
      live = false;
    };
  }, [take.id]);

  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };

  const free = async (op: string, body: Record<string, unknown>) => {
    setBusy(op);
    try {
      const r = await api.post<SalvageStarted>(`/takes/${take.id}/salvage/${op}`, body);
      say(`Making take ${r.take.n} by ${op.replace("_", "-")}.`);
      onMade(r.take.id);
    } catch (e) {
      fail(e, "Could not run it.");
    } finally {
      setBusy(null);
    }
  };

  const paid = async (op: string, body: Record<string, unknown>) => {
    setBusy(op);
    try {
      const r = await api.post<QuoteStarted>(`/takes/${take.id}/salvage/${op}/quote`, { via: "app", ...body });
      if (r.started) say("Queued (free).");
      else onQuote(r.quote);
    } catch (e) {
      fail(e, "Could not quote it.");
    } finally {
      setBusy(null);
    }
  };

  const insertShot = async () => {
    setBusy("insert");
    try {
      const r = await api.post<{ shot?: { code?: string } }>(`/takes/${take.id}/salvage/insert`, {
        in_s: insert.in_s,
        out_s: insert.out_s,
        action: insert.action,
      });
      say(`Insert shot ${r.shot?.code ?? ""} added after this shot.`.replace("  ", " "));
    } catch (e) {
      fail(e, "Could not add the insert shot.");
    } finally {
      setBusy(null);
    }
  };

  const form = (r: SalvageRung) => {
    const blocked = r.blocked.length > 0;
    if (r.op === "retrim")
      return (
        <div className="op-form">
          <label>
            From <input type="number" aria-label="Retrim from" step={0.05} min={0} max={d} value={trim.in_s} onChange={(e) => setTrim({ ...trim, in_s: Number(e.target.value) })} /> s
          </label>
          <label>
            to <input type="number" aria-label="Retrim to" step={0.05} min={0} max={d} value={trim.out_s} onChange={(e) => setTrim({ ...trim, out_s: Number(e.target.value) })} /> s
          </label>
          <span className="small muted">keeps {secs(Math.max(0, trim.out_s - trim.in_s))}</span>
          <Button size="small" variant="primary" disabled={!canEdit} busy={busy === "retrim"} onClick={() => void free("retrim", trim)}>
            Retrim
          </Button>
        </div>
      );
    if (r.op === "punch_in")
      return (
        <div className="op-form">
          <label>
            Scale <input type="number" aria-label="Punch-in scale" step={0.05} min={1.05} max={4} value={punch.scale} onChange={(e) => setPunch({ ...punch, scale: Number(e.target.value) })} />×
          </label>
          <label>
            centre across <input type="number" aria-label="Punch-in centre across" step={0.05} min={0} max={1} value={punch.cx} onChange={(e) => setPunch({ ...punch, cx: Number(e.target.value) })} />
          </label>
          <label>
            down <input type="number" aria-label="Punch-in centre down" step={0.05} min={0} max={1} value={punch.cy} onChange={(e) => setPunch({ ...punch, cy: Number(e.target.value) })} />
          </label>
          <Button size="small" variant="primary" disabled={!canEdit} busy={busy === "punch_in"} onClick={() => void free("punch_in", punch)}>
            Punch in
          </Button>
        </div>
      );
    if (r.op === "flip")
      return (
        <div className="op-form">
          <Button size="small" variant="primary" disabled={!canEdit || blocked} busy={busy === "flip"} onClick={() => void free("flip", {})}>
            Flip
          </Button>
          {blocked && <span className="small muted">Blocked</span>}
        </div>
      );
    if (r.op === "insert")
      return (
        <div className="op-form">
          <label>
            Cover <input type="number" aria-label="Insert from" step={0.05} min={0} max={d} value={insert.in_s} onChange={(e) => setInsert({ ...insert, in_s: Number(e.target.value) })} />–
            <input type="number" aria-label="Insert to" step={0.05} min={0} max={d} value={insert.out_s} onChange={(e) => setInsert({ ...insert, out_s: Number(e.target.value) })} /> s with
          </label>
          <input className="wide" aria-label="Insert shot action" placeholder="gloved hand on the lamp" value={insert.action} onChange={(e) => setInsert({ ...insert, action: e.target.value })} />
          <Button size="small" disabled={!canEdit || !insert.action.trim()} busy={busy === "insert"} onClick={() => void insertShot()}>
            Add insert shot
          </Button>
        </div>
      );
    if (r.op === "reseed")
      return (
        <div className="op-form">
          <label>
            From the frame at <input type="number" aria-label="Re-seed frame time" step={0.05} min={0} max={d} value={reseedAt} onChange={(e) => setReseedAt(Number(e.target.value))} /> s
          </label>
          <Button size="small" disabled={!canRun} busy={busy === "reseed"} onClick={() => void paid("reseed", { t: reseedAt })}>
            Get quote
          </Button>
        </div>
      );
    if (r.op === "reroll")
      return (
        <div className="op-form">
          <Button size="small" disabled={!canRun} busy={busy === "reroll"} onClick={() => void paid("reroll", {})}>
            Get quote
          </Button>
        </div>
      );
    return null;
  };

  return (
    <section className="drawer" aria-label="Salvage" data-testid="salvage">
      <header>
        <h3>Salvage take {take.n}{take.slot ?? ""}</h3>
        <Button size="small" variant="quiet" onClick={onClose}>
          Close
        </Button>
      </header>
      {err && <p className="err">{err}</p>}
      {!menu && !err && <p className="muted small">Loading…</p>}
      {menu && (
        <>
          <p className="small muted" style={{ margin: "6px 0 0" }} data-testid="salvage-source">
            Order: {menu.source.label}
          </p>
          {menu.warnings.map((w) => (
            <p key={w} className="quote-warn small">
              {w}
            </p>
          ))}
          <ol className="ladder">
            {menu.rungs.map((r) => (
              <li key={r.op} data-op={r.op} data-testid={`rung-${r.op}`}>
                <div>
                  <div className="rung-head">
                    <b>{r.label}</b>
                    <Badge tone={r.free ? "stamp" : "neutral"}>{r.free ? "free" : r.cost.kind === "new_shot" ? "new shot" : "paid"}</Badge>
                    <span className="small muted">{r.cost.label}</span>
                  </div>
                  <p className="why">{r.why}</p>
                  {r.blocked.length > 0 && (
                    <ul className="blocked" aria-label={`${r.label} blocked`}>
                      {r.blocked.map((b) => (
                        <li key={b.rule}>{b.reason}</li>
                      ))}
                    </ul>
                  )}
                  {form(r)}
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}
