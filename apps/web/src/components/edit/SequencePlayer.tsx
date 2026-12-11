// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Sequence preview (edit-and-delivery 6.3, design "Proxies and preview playback"): two alternating <video>
// elements, the next one paused on its first frame before the cut, and the audio tracks (voice, music,
// effects) played through Web Audio. One clock drives everything: the AudioContext's, so picture follows
// sound. A picture more than two frames off the clock is re-seeked. At each cut the player logs the frame the
// incoming picture shows against the clock (the boundary log the e2e reads); exact frames come from the
// server render, this is for watching.

import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { clipAt, clipEnd, docLength, fpsOf, picture, sourceKey, timecode, type Clip, type TimelineDoc } from "@/lib/api/edit";
import type { MediaUrls } from "./useMedia";

export interface Boundary {
  clip: string;
  at: number;
  picture: number;
  clock: number;
}

export interface PlayerHandle {
  play: () => Promise<void>;
  pause: () => void;
  toggle: () => void;
  playing: boolean;
}

interface Props {
  doc: TimelineDoc;
  urls: MediaUrls;
  frame: number;
  onFrame: (f: number) => void;
  onPlaying?: (p: boolean) => void;
}

const dbToGain = (db: number) => Math.pow(10, db / 20);

export const SequencePlayer = forwardRef<PlayerHandle, Props>(function SequencePlayer({ doc, urls, frame, onFrame, onPlaying }, ref) {
  const fps = fpsOf(doc);
  const length = docLength(doc);
  const v1 = picture(doc);
  const order = [...v1.clips].sort((a, b) => a.at - b.at);

  const vids = [useRef<HTMLVideoElement>(null), useRef<HTMLVideoElement>(null)];
  const slot = useRef<[string | null, string | null]>([null, null]); // clip id loaded in each element
  const active = useRef(0);
  const [shown, setShown] = useState<{ el: number; on: boolean }>({ el: 0, on: false });
  const [playing, setPlaying] = useState(false);
  const [log, setLog] = useState<Boundary[]>([]);
  const ctx = useRef<AudioContext | null>(null);
  const buffers = useRef(new Map<string, Promise<AudioBuffer | null>>());
  const nodes = useRef<AudioBufferSourceNode[]>([]);
  const clock = useRef<{ t0: number; f0: number } | null>(null);
  const raf = useRef<number | null>(null);
  const pending = useRef<{ clip: Clip } | null>(null);
  const live = useRef({ doc, urls, frame, onFrame });
  live.current = { doc, urls, frame, onFrame };

  const urlOf = (c: Clip) => urls[sourceKey(c.source)] ?? null;
  const next = (c: Clip) => order.find((x) => x.at >= clipEnd(c)) ?? null;

  /** Put clip `c` in element `i`, paused at record frame `f` (inside the clip). */
  const cue = useCallback((i: number, c: Clip, f: number) => {
    const el = vids[i].current;
    const url = live.current.urls[sourceKey(c.source)];
    if (!el || !url) return;
    const t = (c.src_in + (f - c.at) + 0.25) / fpsOf(live.current.doc);
    slot.current[i] = c.id;
    if (el.dataset.src !== url) {
      el.dataset.src = url;
      el.src = url;
      el.addEventListener("loadedmetadata", () => (el.currentTime = t), { once: true });
    } else if (Math.abs(el.currentTime - t) > 0.5 / fpsOf(live.current.doc)) el.currentTime = t;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refs only
  }, []);

  // Paused: show the frame under the playhead.
  useEffect(() => {
    if (playing) return;
    const c = clipAt(v1, frame);
    if (!c) return setShown((s) => ({ ...s, on: false }));
    cue(active.current, c, frame);
    vids[active.current].current?.pause();
    setShown({ el: active.current, on: true });
    const n = next(c);
    if (n) cue(1 - active.current, n, n.at);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frame, playing, doc, urls]);

  // Decode the audio tracks ahead of play.
  useEffect(() => {
    for (const t of doc.tracks)
      if (t.kind !== "video")
        for (const c of t.clips) {
          const url = urls[sourceKey(c.source)];
          if (url && !buffers.current.has(url)) buffers.current.set(url, decode(url));
        }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc, urls]);

  function audio(): AudioContext {
    if (!ctx.current) ctx.current = new AudioContext();
    return ctx.current;
  }

  async function decode(url: string): Promise<AudioBuffer | null> {
    try {
      const data = await (await fetch(url)).arrayBuffer();
      return await audio().decodeAudioData(data);
    } catch {
      return null;
    }
  }

  const stopAll = useCallback(() => {
    if (raf.current) cancelAnimationFrame(raf.current);
    raf.current = null;
    for (const n of nodes.current) {
      try {
        n.stop();
      } catch {
        /* not started */
      }
    }
    nodes.current = [];
    vids.forEach((v) => v.current?.pause());
    clock.current = null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pause = useCallback(() => {
    stopAll();
    setPlaying(false);
    onPlaying?.(false);
  }, [stopAll, onPlaying]);

  const tick = useCallback(() => {
    const ac = ctx.current;
    const c0 = clock.current;
    if (!ac || !c0) return;
    const { doc: d } = live.current;
    const r = fpsOf(d);
    const f = c0.f0 + (ac.currentTime - c0.t0) * r;
    const end = docLength(d);
    if (f >= end) {
      live.current.onFrame(Math.max(0, end - 1));
      pause();
      return;
    }
    live.current.onFrame(Math.floor(f));
    const track = picture(d);
    const cur = clipAt(track, f + 0.5); // switch half a frame early to absorb play() latency
    if (!cur) {
      vids.forEach((v) => v.current?.pause());
      setShown((s) => (s.on ? { ...s, on: false } : s));
    } else {
      let a = active.current;
      if (slot.current[a] !== cur.id) {
        const b = 1 - a;
        if (slot.current[b] === cur.id) {
          active.current = a = b;
          pending.current = { clip: cur };
          vids[1 - b].current?.pause();
        } else cue(a, cur, Math.max(cur.at, f));
        vids[a].current?.play().catch(() => undefined);
        setShown({ el: a, on: true });
        const n = track.clips.filter((x) => x.at >= clipEnd(cur)).sort((x, y) => x.at - y.at)[0];
        if (n) cue(1 - a, n, n.at);
      }
      const el = vids[a].current;
      if (el && !el.paused) {
        const pic = cur.at + (el.currentTime * r - cur.src_in);
        const p = pending.current;
        if (p && p.clip.id === cur.id && el.currentTime * r > cur.src_in + 0.3) {
          setLog((l) => [...l, { clip: cur.id, at: cur.at, picture: Math.floor(pic), clock: Math.floor(f) }]);
          pending.current = null;
        } else if (Math.abs(pic - f) > 2) el.currentTime = (cur.src_in + (f - cur.at)) / r;
      } else if (el && el.paused) el.play().catch(() => undefined);
    }
    raf.current = requestAnimationFrame(tick);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pause, cue]);

  const play = useCallback(async () => {
    if (clock.current) return;
    const ac = audio();
    await ac.resume();
    const { doc: d, urls: u } = live.current;
    const r = fpsOf(d);
    const end = docLength(d);
    let f0 = live.current.frame;
    if (f0 >= end - 1) f0 = 0;
    setLog([]);
    const t0 = ac.currentTime + 0.05;
    clock.current = { t0, f0 };
    for (const t of d.tracks) {
      if (t.kind === "video") continue;
      for (const c of t.clips) {
        const e = clipEnd(c);
        if (e <= f0) continue;
        const url = u[sourceKey(c.source)];
        const buf = url ? await buffers.current.get(url) : null;
        if (!buf || !clock.current) continue;
        const skip = Math.max(0, f0 - c.at);
        const node = ac.createBufferSource();
        node.buffer = buf;
        const g = ac.createGain();
        g.gain.value = dbToGain((c.gain_db ?? 0) + (t.gain_db ?? 0));
        node.connect(g).connect(ac.destination);
        node.start(t0 + Math.max(0, c.at - f0) / r, (c.src_in + skip) / r, (e - c.at - skip) / r);
        nodes.current.push(node);
      }
    }
    const cur = clipAt(picture(d), f0);
    if (cur) {
      cue(active.current, cur, f0);
      setShown({ el: active.current, on: true });
      vids[active.current].current?.play().catch(() => undefined);
    }
    setPlaying(true);
    onPlaying?.(true);
    raf.current = requestAnimationFrame(tick);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, cue, onPlaying]);

  useEffect(() => stopAll, [stopAll]);

  useImperativeHandle(ref, () => ({ play, pause, toggle: () => (clock.current ? pause() : void play()), playing }), [play, pause, playing]);

  const cur = clipAt(v1, frame);
  return (
    <div className="viewer" data-testid="viewer" data-frame={frame} data-playing={playing}>
      {[0, 1].map((i) => (
        <video key={i} ref={vids[i]} muted playsInline preload="auto" data-active={shown.on && shown.el === i} />
      ))}
      {!shown.on && <div className="blackframe">{length ? "" : "Nothing on the timeline yet."}</div>}
      <span className="tc" data-testid="timecode">
        {cur ? `${cur.id} · ` : ""}
        {timecode(frame, fps)}
      </span>
      <ol className="sr-only" data-testid="boundary-log">
        {log.map((b, i) => (
          <li key={i} data-clip={b.clip} data-at={b.at} data-picture={b.picture} data-clock={b.clock}>
            {b.clip} at {b.at}: picture {b.picture}, clock {b.clock}
          </li>
        ))}
      </ol>
    </div>
  );
});
