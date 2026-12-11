// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { refusal } from "@/lib/api/generation";
import { OPEN, secs, useMediaUrl, type Pair, type SelectsStarted, type VideoTake } from "./api";

interface Range {
  take_id: string;
  in_s: number;
  out_s: number;
}

const round = (n: number) => Math.round(n * 100) / 100;

/**
 * A pair's takes A and B side by side under one controller: play, pause and the scrub bar move both
 * (design: shared currentTime on scrub, play/pause together). For a cut-inside shot the director keeps
 * ranges of each take as ordered selects and cuts them into one take; for a take-whole shot, one take is
 * kept whole by choosing it.
 */
export function PairPlayer({
  pair,
  shotCode,
  canEdit,
  canChoose,
  onChanged,
  onChoose,
  onOpenTake,
}: {
  pair: Pair;
  shotCode: string;
  canEdit: boolean;
  canChoose: boolean;
  onChanged: (focusTakeId?: string) => Promise<void> | void;
  onChoose: (t: VideoTake) => Promise<void>;
  onOpenTake: (id: string) => void;
}) {
  const say = useToast();
  const sources = pair.takes.filter((t) => t.slot === "A" || t.slot === "B");
  const refs = useRef<Record<string, HTMLVideoElement | null>>({});
  const [t, setT] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const durs = sources.map((x) => x.duration_s ?? 0);
  const maxDur = Math.max(0, ...durs);
  const ready = sources.length === 2 && sources.every((x) => x.state === "ready" && x.media_id);
  const cutInside = pair.pair_type === "selects";

  // ---- the selects being edited: the stored ones until the person changes them ---------------------
  const stored = JSON.stringify(pair.selects.map((s) => [s.take_id, s.in_s, s.out_s]));
  const [ranges, setRanges] = useState<Range[]>([]);
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (dirty) return; // a background refresh never overwrites ranges being typed
    setRanges(pair.selects.map((s) => ({ take_id: s.take_id, in_s: s.in_s, out_s: s.out_s })));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `stored` is the selects' identity
  }, [stored, dirty]);
  const edit = (next: Range[]) => {
    setRanges(next);
    setDirty(true);
  };
  const total = round(ranges.reduce((a, r) => a + Math.max(0, r.out_s - r.in_s), 0));
  const slotOf = (id: string) => sources.find((x) => x.id === id)?.slot ?? "?";
  const durOf = (id: string) => sources.find((x) => x.id === id)?.duration_s ?? 0;
  const problem = (r: Range, i: number): string | null => {
    if (!(r.out_s > r.in_s) || r.in_s < 0) return `Range ${i + 1} must end after it starts.`;
    if (r.out_s > durOf(r.take_id) + 1e-6) return `Range ${i + 1} must lie within take ${slotOf(r.take_id)} (0–${durOf(r.take_id)} s).`;
    return null;
  };
  const problems = ranges.map(problem).filter(Boolean) as string[];

  // ---- one controller for both videos ---------------------------------------------------------------
  const videos = () => sources.map((x) => refs.current[x.id]).filter((v): v is HTMLVideoElement => !!v);
  const seek = useCallback(
    (to: number) => {
      for (const v of sources.map((x) => refs.current[x.id])) {
        if (!v) continue;
        const d = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : to;
        v.currentTime = Math.min(to, d);
      }
      setT(to);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the takes' ids are the identity
    [sources.map((x) => x.id).join()],
  );
  const play = async () => {
    const vs = videos();
    if (vs.every((v) => v.ended || v.currentTime >= (v.duration || 0) - 0.01)) seek(0);
    setPlaying(true);
    await Promise.all(vs.map((v) => v.play().catch(() => undefined)));
  };
  const pause = () => {
    for (const v of videos()) v.pause();
    setPlaying(false);
    const lead = videos()[0];
    if (lead) seek(lead.currentTime); // land both on the same frame
  };
  const onTime = (x: VideoTake) => {
    const v = refs.current[x.id];
    if (!v || !playing) return;
    // the longer take drives the shared clock; the shorter one holds its last frame
    const lead = sources.reduce((a, b) => ((b.duration_s ?? 0) > (a.duration_s ?? 0) ? b : a), sources[0]);
    if (x.id === lead.id) setT(v.currentTime);
  };
  const onEnded = () => {
    if (videos().every((v) => v.ended)) setPlaying(false);
  };

  // ---- actions --------------------------------------------------------------------------------------
  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };
  const save = async (): Promise<boolean> => {
    if (problems.length) {
      say(problems[0], { bad: true });
      return false;
    }
    setBusy("save");
    try {
      await api.put<Pair>(`/pairs/${pair.id}/selects`, { ranges });
      setDirty(false);
      await onChanged();
      return true;
    } catch (e) {
      fail(e, "Could not save the selects.");
      return false;
    } finally {
      setBusy(null);
    }
  };
  const render = async () => {
    if (dirty && !(await save())) return;
    setBusy("render");
    try {
      const r = await api.post<SelectsStarted>(`/pairs/${pair.id}/selects/render`);
      say(`Cutting the selects into ${r.take.label}.`);
      await onChanged(r.take.id);
    } catch (e) {
      fail(e, "Could not cut the selects.");
    } finally {
      setBusy(null);
    }
  };
  const add = (x: VideoTake) => {
    const d = x.duration_s ?? 0;
    const a = round(Math.min(t, Math.max(0, d - 0.1)));
    edit([...ranges, { take_id: x.id, in_s: a, out_s: round(Math.min(d, a + Math.max(0.1, d / 2))) }]);
  };
  const setAt = (i: number, patch: Partial<Range>) => edit(ranges.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const move = (i: number, by: number) => {
    const j = i + by;
    if (j < 0 || j >= ranges.length) return;
    const next = [...ranges];
    [next[i], next[j]] = [next[j], next[i]];
    edit(next);
  };

  const derived = pair.takes.filter((x) => x.relation === "selects");
  const label = (x: VideoTake) => `Take ${x.n}${x.slot ?? ""}`;

  return (
    <section className="ws-panel pair" aria-label={`Pair ${pair.takes.map((x) => x.n)[0] ?? ""}`} data-testid="pair" data-pair-type={pair.pair_type}>
      <div className="pair-head">
        <h3>
          {pair.tier === "final" ? "Final" : "Draft"} pair · {cutInside ? "cut inside: keep the better seconds of each" : "take whole: keep one take"}
        </h3>
        <span className="small muted">{OPEN.has(pair.state) ? "Generating…" : pair.state}</span>
      </div>
      <div className="pair-grid">
        {sources.map((x) => (
          <SourceVideo
            key={x.id}
            ref={(el) => {
              refs.current[x.id] = el;
            }}
            take={x}
            shotCode={shotCode}
            ranges={ranges.filter((r) => r.take_id === x.id)}
            t={t}
            onTime={() => onTime(x)}
            onEnded={onEnded}
          />
        ))}
      </div>
      {ready && (
        <div className="pair-controls">
          <Button size="small" onClick={() => void (playing ? pause() : play())} aria-label={playing ? "Pause both takes" : "Play both takes"}>
            {playing ? "Pause" : "Play"}
          </Button>
          <input
            type="range"
            aria-label="Scrub both takes"
            min={0}
            max={maxDur || 0}
            step={0.01}
            value={Math.min(t, maxDur)}
            onChange={(e) => {
              if (playing) pause();
              seek(Number(e.target.value));
            }}
          />
          <span className="tc" data-testid="pair-time">
            {t.toFixed(2)} s
          </span>
        </div>
      )}

      {ready && cutInside && (
        <div className="selects" data-testid="selects">
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Take</th>
                <th>In (s)</th>
                <th>Out (s)</th>
                <th>Length</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {ranges.map((r, i) => (
                <tr key={i} data-testid="select-range">
                  <td>{i + 1}</td>
                  <td>
                    <select aria-label={`Range ${i + 1} take`} value={r.take_id} disabled={!canEdit} onChange={(e) => setAt(i, { take_id: e.target.value })}>
                      {sources.map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.slot}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <input
                      type="number"
                      aria-label={`Range ${i + 1} in`}
                      step={0.05}
                      min={0}
                      value={r.in_s}
                      disabled={!canEdit}
                      onChange={(e) => setAt(i, { in_s: Number(e.target.value) })}
                    />{" "}
                    {canEdit && (
                      <button type="button" className="btn quiet small" onClick={() => setAt(i, { in_s: round(t) })} aria-label={`Range ${i + 1} in at the playhead`}>
                        ⇤ here
                      </button>
                    )}
                  </td>
                  <td>
                    <input
                      type="number"
                      aria-label={`Range ${i + 1} out`}
                      step={0.05}
                      min={0}
                      value={r.out_s}
                      disabled={!canEdit}
                      onChange={(e) => setAt(i, { out_s: Number(e.target.value) })}
                    />{" "}
                    {canEdit && (
                      <button type="button" className="btn quiet small" onClick={() => setAt(i, { out_s: round(t) })} aria-label={`Range ${i + 1} out at the playhead`}>
                        here ⇥
                      </button>
                    )}
                  </td>
                  <td>{secs(Math.max(0, r.out_s - r.in_s))}</td>
                  <td>
                    {canEdit && (
                      <>
                        <button type="button" className="btn quiet small" aria-label={`Move range ${i + 1} up`} onClick={() => move(i, -1)} disabled={i === 0}>
                          ↑
                        </button>
                        <button type="button" className="btn quiet small" aria-label={`Remove range ${i + 1}`} onClick={() => edit(ranges.filter((_, j) => j !== i))}>
                          Remove
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
              {ranges.length === 0 && (
                <tr>
                  <td colSpan={6} className="hint">
                    No selects yet. Scrub to a good moment and add a range from take A or B; they play in this order.
                  </td>
                </tr>
              )}
            </tbody>
            <tfoot>
              <tr>
                <td colSpan={4} className="small muted">
                  {dirty ? "Not saved yet." : pair.selects.length ? "Saved." : ""}
                </td>
                <td className="total" data-testid="selects-total">
                  {secs(total)}
                </td>
                <td />
              </tr>
            </tfoot>
          </table>
          {problems.length > 0 && <p className="err small">{problems[0]}</p>}
          {canEdit && (
            <div className="row" style={{ marginTop: 10 }}>
              {sources.map((x) => (
                <Button key={x.id} size="small" variant="quiet" onClick={() => add(x)}>
                  Add range from take {x.slot}
                </Button>
              ))}
              <Button size="small" onClick={() => void save()} busy={busy === "save"} disabled={!dirty || ranges.length === 0}>
                Save selects
              </Button>
              <Button size="small" variant="primary" onClick={() => void render()} busy={busy === "render"} disabled={ranges.length === 0}>
                Cut selects into a take
              </Button>
            </div>
          )}
          {derived.length > 0 && (
            <p className="small" style={{ marginTop: 8 }}>
              Cut from these selects:{" "}
              {derived.map((x) => (
                <button key={x.id} type="button" className="btn quiet small" onClick={() => onOpenTake(x.id)}>
                  {label(x)} ({OPEN.has(x.state) ? "cutting…" : x.state}){x.chosen ? " · chosen" : ""}
                </button>
              ))}
            </p>
          )}
        </div>
      )}

      {ready && !cutInside && canChoose && (
        <div className="row" style={{ marginTop: 10 }}>
          {sources.map((x) => (
            <Button key={x.id} size="small" variant={x.chosen ? "default" : "primary"} disabled={x.chosen} onClick={() => void onChoose(x)}>
              {x.chosen ? `Take ${x.slot} is kept` : `Keep take ${x.slot} whole`}
            </Button>
          ))}
        </div>
      )}
    </section>
  );
}

const SourceVideo = forwardRef<
  HTMLVideoElement | null,
  { take: VideoTake; shotCode: string; ranges: Range[]; t: number; onTime: () => void; onEnded: () => void }
>(function SourceVideo({ take, shotCode, ranges, t, onTime, onEnded }, ref) {
  const url = useMediaUrl(take.state === "ready" ? take.media_id : null);
  const v = useRef<HTMLVideoElement>(null);
  useImperativeHandle(ref, () => v.current as HTMLVideoElement, [url]);
  const d = take.duration_s ?? 0;
  const pct = (s: number) => `${d ? Math.min(100, (s / d) * 100) : 0}%`;
  return (
    <div>
      <div className="take-stage" data-testid={`take-${take.slot}`}>
        {url ? (
          <video ref={v} src={url} muted playsInline preload="auto" aria-label={`${shotCode} take ${take.slot}`} onTimeUpdate={onTime} onEnded={onEnded} />
        ) : (
          <span className="blankframe">{OPEN.has(take.state) ? "Generating…" : take.error ?? take.state}</span>
        )}
        <span className="edge-num">
          {shotCode} · TAKE {take.n}
          {take.slot}
          {take.model_id ? ` · ${take.model_id.toUpperCase()}` : ""}
        </span>
        <span className="tc">{secs(take.duration_s)}</span>
      </div>
      <div className="range-bar" aria-hidden="true">
        {ranges.map((r, i) => (
          <i key={i} style={{ left: pct(r.in_s), width: `calc(${pct(r.out_s)} - ${pct(r.in_s)})` }} />
        ))}
        <b style={{ left: pct(Math.min(t, d)) }} />
      </div>
      <div className="small muted" style={{ marginTop: 4, display: "flex", gap: 6, alignItems: "center" }}>
        Take {take.slot} {take.seed !== null && take.seed !== undefined && <>· seed {take.seed}</>}
        {take.chosen && <Badge tone="stamp">chosen</Badge>}
        {take.needs_look && <Badge tone="flag">needs a look</Badge>}
      </div>
    </div>
  );
});
