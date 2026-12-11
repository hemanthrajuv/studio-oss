// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Music grid (beat-grid): add a song (analysed in the background: tempo, bars, downbeats, vocal regions),
// see its waveform with bar and beat marks, vocal regions and the shot cuts, choose it as the project's
// grid with an offset, snap shot lengths to bars or beats, and undo the last snap.
// Shown only when the project's template has a music stage (e.g. a music video).

import "./prepro.css";
import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactElement } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useProject } from "@/components/board/ProjectShell";
import { useToast } from "@/components/Toast";
import { clock, preproApi, type BeatGrid, type MusicTrack, type Shot, type SnapResult } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";

const lastTrackKey = (pid: string) => `studio.music.track.${pid}`;

export function MusicPage({ projectId }: { projectId: string }) {
  const { stages } = useProject();
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const [grid, setGrid] = useState<BeatGrid | null>(null);
  const [track, setTrack] = useState<MusicTrack | null>(null);
  const [shots, setShots] = useState<Shot[]>([]);
  const [offset, setOffset] = useState("0");
  const [sig, setSig] = useState<"4/4" | "3/4">("4/4");
  const [busy, setBusy] = useState<string | null>(null);
  const [last, setLast] = useState<SnapResult | null>(null);

  const load = useCallback(async () => {
    try {
      const [g, s] = await Promise.all([pp.grid(), pp.shots().catch(() => [] as Shot[])]);
      setGrid(g);
      setShots(s);
      setOffset(String(g.offset_s ?? 0));
      const tid = g.track_id ?? (typeof window !== "undefined" ? window.localStorage.getItem(lastTrackKey(projectId)) : null);
      if (tid) setTrack(await pp.track(tid).catch(() => null));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the music grid.", { bad: true });
    }
  }, [pp, projectId, say]);

  useEffect(() => {
    void load();
  }, [load]);

  // poll while the track is being analysed
  useEffect(() => {
    if (!track || track.state === "ready" || track.state === "failed") return;
    const t = setInterval(async () => setTrack(await pp.track(track.id).catch(() => track)), 1500);
    return () => clearInterval(t);
  }, [track, pp]);

  const hasMusic = stages?.some((s) => s.kind === "music");
  if (stages && !hasMusic)
    return (
      <div className="pp">
        <div className="desk full">
          <EmptyState>This project has no music stage. The music grid is for projects cut to a song, such as a music video.</EmptyState>
        </div>
      </div>
    );

  const add = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setBusy("add");
    try {
      const asset = await pp.upload(file);
      const r = await pp.addTrack(asset.id, file.name.replace(/\.[^.]+$/, ""), sig);
      window.localStorage.setItem(lastTrackKey(projectId), r.track.id);
      setTrack(r.track);
      say(`Analysing ${r.track.title}…`);
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not add the track.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const useGrid = async () => {
    if (!track) return;
    setBusy("grid");
    try {
      setGrid(await pp.setGrid(track.id, Number(offset) || 0));
      say(`The beat grid is ${track.title} from ${Number(offset) || 0} s.`);
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not set the grid.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const snap = async (to: "bars" | "beats") => {
    setBusy(to);
    try {
      const r = await pp.snap(to);
      setLast(r);
      say(r.changes.length ? `Snapped ${r.changes.length} shot${r.changes.length === 1 ? "" : "s"} to ${to}.` : "Every cut is already on the grid.");
      setShots(await pp.shots());
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not snap.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const undo = async () => {
    setBusy("undo");
    try {
      const r = await pp.undoSnap();
      setLast(null);
      say(`Put back ${r.changes.length} shot length${r.changes.length === 1 ? "" : "s"}.`);
      setShots(await pp.shots());
    } catch (err) {
      say(err instanceof Error ? err.message : "Nothing to undo.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const isGrid = !!track && grid?.track_id === track.id;
  const offsetChanged = isGrid && Number(offset) !== Number(grid?.offset_s ?? 0);
  const byId = new Map(shots.map((s) => [s.id, s]));

  return (
    <div className="pp" data-testid="music-page">
      <div className="desk">
        <article className="page">
          <h1 className="title">Music</h1>
          <p className="lede">Drop in the song. Studio measures its tempo, bars and vocals, so shots can be cut on the music.</p>

          {!track ? (
            <EmptyState>No song yet.</EmptyState>
          ) : (
            <>
              <div className="page-head" style={{ margin: "0 0 12px" }}>
                <span>
                  <b>{track.title}</b> · <span data-testid="track-state">{track.state === "ready" ? "analysed" : track.state}</span>
                  {isGrid && " · the project's beat grid"}
                </span>
              </div>
              {track.state === "failed" && <p className="err">{track.error ?? "The analysis failed."}</p>}
              {track.state === "ready" && (
                <>
                  <div className="stats" data-testid="track-stats">
                    <span>
                      Tempo <b data-testid="tempo">{track.tempo_bpm?.toFixed(1)}</b> BPM
                    </span>
                    <span>
                      <b>{track.time_signature}</b>
                    </span>
                    <span>
                      <b data-testid="bars">{track.bar_count}</b> bars
                    </span>
                    <span>
                      <b>{clock(track.duration_s ?? 0)}</b> long
                    </span>
                    <span>
                      Vocals: <b>{track.vocal_regions.length}</b> region{track.vocal_regions.length === 1 ? "" : "s"} ({track.vocal_method === "stem" ? "separated stem" : "estimate"})
                    </span>
                  </div>
                  <Waveform track={track} pp={pp} offset={isGrid ? grid!.offset_s : Number(offset) || 0} shots={shots} />
                </>
              )}
            </>
          )}

          {shots.length > 0 && (
            <>
              <h3 className="sec">Shot lengths</h3>
              <table className="shots" data-testid="shot-lengths">
                <thead>
                  <tr>
                    <th>Shot</th>
                    <th>Action</th>
                    <th>Seconds</th>
                    <th>Cut at</th>
                  </tr>
                </thead>
                <tbody>
                  {shots.reduce<{ rows: ReactElement[]; t: number }>(
                    (acc, s) => {
                      const t = acc.t + s.seconds;
                      const ch = last?.changes.find((c) => c.shot_id === s.id);
                      acc.rows.push(
                        <tr key={s.id} data-shot={s.code}>
                          <td className="code">{s.code}</td>
                          <td>
                            {s.action}
                            {s.keep_length && <span className="tag" style={{ marginLeft: 6 }}>keep length</span>}
                          </td>
                          <td data-testid="seconds">
                            {s.seconds.toFixed(2)}
                            {ch && <span className="hint"> (was {ch.before.toFixed(2)})</span>}
                          </td>
                          <td>{clock(t)}</td>
                        </tr>,
                      );
                      return { rows: acc.rows, t };
                    },
                    { rows: [], t: 0 },
                  ).rows}
                </tbody>
              </table>
            </>
          )}
        </article>

        <aside>
          {canEdit && (
            <section>
              <h4>{track ? "Another song" : "Add the song"}</h4>
              <div className="field">
                <label htmlFor="sig">Time signature</label>
                <select id="sig" className="input" value={sig} onChange={(e) => setSig(e.target.value as "4/4" | "3/4")}>
                  <option value="4/4">4/4</option>
                  <option value="3/4">3/4</option>
                </select>
              </div>
              <label className="btn" style={{ display: "inline-block" }} aria-busy={busy === "add"}>
                Choose an audio file…
                <input type="file" accept="audio/wav,audio/x-wav,audio/mpeg,audio/flac,.wav,.mp3,.flac" className="sr-only" aria-label="Audio file" onChange={add} />
              </label>
              <p className="hint">WAV, MP3 or FLAC.</p>
            </section>
          )}

          {track?.state === "ready" && canEdit && (
            <section>
              <h4>Beat grid</h4>
              <div className="field">
                <label htmlFor="offset">Film starts at (seconds into the song)</label>
                <input id="offset" className="input" type="number" min={0} step={0.1} value={offset} onChange={(e) => setOffset(e.target.value)} />
              </div>
              <Button variant={isGrid && !offsetChanged ? "default" : "primary"} onClick={useGrid} busy={busy === "grid"} disabled={isGrid && !offsetChanged}>
                {isGrid ? (offsetChanged ? "Move the grid" : "This is the grid") : "Use as the beat grid"}
              </Button>
            </section>
          )}

          {isGrid && canEdit && (
            <section data-testid="snap-panel">
              <h4>Snap shot lengths</h4>
              <p className="hint">Each cut moves to the nearest bar (or beat). Shots marked “keep length” stay as they are.</p>
              {shots.length === 0 ? (
                <p className="hint">No shots yet: create them from the scene cards first.</p>
              ) : (
                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  <Button onClick={() => snap("bars")} busy={busy === "bars"}>
                    Snap to bars
                  </Button>
                  <Button onClick={() => snap("beats")} busy={busy === "beats"}>
                    Snap to beats
                  </Button>
                  <Button variant="quiet" onClick={undo} busy={busy === "undo"}>
                    Undo snap
                  </Button>
                </div>
              )}
              {last && last.changes.length > 0 && (
                <ul className="vlist" style={{ marginTop: 10 }} aria-label="Last snap">
                  {last.changes.map((c) => (
                    <li key={c.shot_id}>
                      {byId.get(c.shot_id)?.code ?? "shot"}: {c.before.toFixed(2)} → {c.after.toFixed(2)} s
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

/** The waveform (decoded in the browser from the track's file) with bar and beat marks, vocal regions and
 *  the shot cuts, all in film time from the offset. */
function Waveform({ track, pp, offset, shots }: { track: MusicTrack; pp: ReturnType<typeof preproApi>; offset: number; shots: Shot[] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const duration = Math.max(0.1, (track.duration_s ?? 0) - offset);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const { url } = await pp.mediaUrl(track.media_id);
        const buf = await (await fetch(url)).arrayBuffer();
        const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        const audio = await new Ctx().decodeAudioData(buf);
        const ch = audio.getChannelData(0);
        const n = 800;
        const step = Math.max(1, Math.floor(ch.length / n));
        const out: number[] = [];
        for (let i = 0; i < n; i++) {
          let m = 0;
          for (let j = i * step; j < Math.min(ch.length, (i + 1) * step); j++) m = Math.max(m, Math.abs(ch[j]));
          out.push(m);
        }
        if (live) setPeaks(out);
      } catch {
        if (live) setPeaks([]);
      }
    })();
    return () => {
      live = false;
    };
  }, [track.media_id, pp]);

  useEffect(() => {
    const c = canvas.current;
    if (!c || !peaks || !peaks.length) return;
    const w = (c.width = c.clientWidth * 2);
    const h = (c.height = c.clientHeight * 2);
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, w, h);
    g.fillStyle = getComputedStyle(c).getPropertyValue("--ink") || "#1d2024";
    const total = track.duration_s ?? 1;
    // only the part from the offset onwards is the film
    const from = Math.floor((offset / total) * peaks.length);
    const shown = peaks.slice(from);
    const bw = w / Math.max(1, shown.length);
    shown.forEach((p, i) => {
      const bh = Math.max(1, p * h * 0.9);
      g.fillRect(i * bw, (h - bh) / 2, Math.max(1, bw - 0.5), bh);
    });
  }, [peaks, offset, track.duration_s]);

  const x = (t: number) => `${Math.min(100, Math.max(0, (t / duration) * 100))}%`;
  // marks within 50 ms before the film start count as on it (beat times are measured, not exact)
  const beats = track.beats.map((b) => b - offset).filter((b) => b >= -0.05);
  const downs = track.downbeats.map((b) => b - offset).filter((b) => b >= -0.05);
  let t = 0;
  const cuts = shots.map((s) => ({ code: s.code, at: (t += s.seconds) }));

  return (
    <div className="wave" data-testid="waveform" aria-label="Waveform with bars, beats, vocals and cuts">
      <canvas ref={canvas} />
      {beats.map((b, i) => (
        <i key={`b${i}`} className="mark" style={{ left: x(b) }} />
      ))}
      {downs.map((d, i) => (
        <i key={`d${i}`} className="mark bar" style={{ left: x(d) }} data-bar={i + 1}>
          <span>{i + 1}</span>
        </i>
      ))}
      {track.vocal_regions.map((r, i) => {
        const s = Number((r as { start?: number }).start ?? 0) - offset;
        const e = Number((r as { end?: number }).end ?? 0) - offset;
        return e > 0 ? <i key={`v${i}`} className="vocal" title="Vocals" style={{ left: x(Math.max(0, s)), width: `calc(${x(e)} - ${x(Math.max(0, s))})` }} /> : null;
      })}
      {cuts.map((c) => (
        <i key={c.code} className="cut" style={{ left: x(c.at) }} data-cut={c.code}>
          <span>{c.code}</span>
        </i>
      ))}
    </div>
  );
}
