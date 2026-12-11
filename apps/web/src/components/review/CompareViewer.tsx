// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import type React from "react";
import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { Button } from "@/components/Button";
import type { DiffRow } from "@/lib/api/review";
import { frameAt, timecode, timeOf } from "./FramePlayer";

export interface CompareSide {
  label: string;
  src: string | null | undefined;
  isVideo: boolean;
  fps?: number | null;
  duration?: number | null;
}

const FIELD_LABEL: Record<string, string> = {
  prompt_typed: "Prompt as typed",
  prompt_sent: "Prompt as sent",
  presets: "Presets",
  references: "References",
  lock_versions: "Lock versions",
  model: "Model",
  seed: "Seed",
  settings: "Settings",
  source_keyframe_id: "Source keyframe",
  range: "Range",
  motion_prompt: "Motion prompt",
};

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") return String(v);
  const s = JSON.stringify(v);
  return s.length > 400 ? `${s.slice(0, 400)}…` : s;
}

/**
 * Two outputs side by side or as a wipe. Videos run from one clock: the longer clip is the master, the
 * follower is pulled back to it when it drifts more than half a frame, and holds its last frame once the
 * master runs past its end. Frame stepping seeks both to the same frame number of their own timelines.
 */
export function CompareViewer({ a, b, diff }: { a: CompareSide; b: CompareSide; diff?: DiffRow[] | null }) {
  const [mode, setMode] = useState<"side" | "wipe">("side");
  const [pos, setPos] = useState(50);
  const va = useRef<HTMLVideoElement>(null);
  const vb = useRef<HTMLVideoElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [frames, setFrames] = useState<[number, number]>([0, 0]);
  const [playing, setPlaying] = useState(false);
  const [ratio, setRatio] = useState<number | null>(null);
  const video = a.isVideo && b.isVideo;
  const fa = a.fps || 24;
  const fb = b.fps || 24;

  const durOf = (v: HTMLVideoElement | null, side: CompareSide) =>
    v && Number.isFinite(v.duration) && v.duration > 0 ? v.duration : side.duration ?? 0;
  const lastOf = (v: HTMLVideoElement | null, side: CompareSide, fps: number) => Math.max(0, Math.ceil(durOf(v, side) * fps) - 1);

  /** The master is the longer clip; the other follows it. */
  const roles = useCallback(() => {
    const aLong = durOf(va.current, a) >= durOf(vb.current, b);
    return aLong
      ? { m: va.current, f: vb.current, mf: fa, ff: fb, fSide: b, mi: 0 }
      : { m: vb.current, f: va.current, mf: fb, ff: fa, fSide: a, mi: 1 };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [a, b, fa, fb]);

  const report = useCallback(() => {
    setFrames([va.current ? frameAt(va.current.currentTime, fa, va.current.duration) : 0, vb.current ? frameAt(vb.current.currentTime, fb, vb.current.duration) : 0]);
  }, [fa, fb]);

  // One clock: follow the master every frame and keep the follower within half a frame of it.
  useEffect(() => {
    if (!video) return;
    let raf = 0;
    const tick = () => {
      const { m, f, ff, fSide } = roles();
      if (m && f) {
        const t = m.currentTime;
        const end = durOf(f, fSide);
        if (t >= end - 0.5 / ff) {
          // the shorter clip holds its last frame while the master keeps playing
          if (!f.paused) f.pause();
          const hold = timeOf(lastOf(f, fSide, ff), ff);
          if (Math.abs(f.currentTime - hold) > 0.5 / ff) f.currentTime = hold;
        } else {
          if (Math.abs(f.currentTime - t) > 0.5 / ff) f.currentTime = t;
          if (!m.paused && f.paused) void f.play();
          if (m.paused && !f.paused) f.pause();
        }
      }
      report();
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [video, roles, report]);

  const toggle = () => {
    const { m, f, fSide } = roles();
    if (!m) return;
    if (m.paused) {
      if (m.ended || m.currentTime >= durOf(m, fSide === a ? b : a) - 0.01) m.currentTime = 0;
      void m.play();
      if (f && f.currentTime < durOf(f, fSide) - 0.05) void f.play();
    } else {
      m.pause();
      f?.pause();
    }
  };

  const seek = (n: number) => {
    const A = va.current;
    const B = vb.current;
    if (!A || !B) return;
    A.pause();
    B.pause();
    const max = Math.max(lastOf(A, a, fa), lastOf(B, b, fb));
    const target = Math.min(Math.max(0, n), max);
    A.currentTime = timeOf(Math.min(target, lastOf(A, a, fa)), fa);
    B.currentTime = timeOf(Math.min(target, lastOf(B, b, fb)), fb);
    setFrames([Math.min(target, lastOf(A, a, fa)), Math.min(target, lastOf(B, b, fb))]);
  };
  const master = roles().mi;
  const step = (d: number) => seek(frames[master] + d);

  // ---- wipe divider ----------------------------------------------------------------------------------
  const dragging = useRef(false);
  const setFromPointer = (e: RPointerEvent<HTMLElement>) => {
    const r = box.current?.getBoundingClientRect();
    if (!r) return;
    setPos(Math.round(Math.min(100, Math.max(0, ((e.clientX - r.left) / r.width) * 100))));
  };

  const media = (s: CompareSide, ref: React.RefObject<HTMLVideoElement | null>, first: boolean) =>
    !s.src ? (
      <span className="rv-blank">No picture.</span>
    ) : s.isVideo ? (
      <video
        ref={ref}
        src={s.src}
        muted
        playsInline
        preload="auto"
        aria-label={s.label}
        onLoadedMetadata={(e) => {
          const v = e.currentTarget;
          if (first && v.videoWidth) setRatio(v.videoWidth / v.videoHeight);
          report();
        }}
        onSeeked={report}
        onPlay={() => first && setPlaying(true)}
        onPause={() => setPlaying(!(va.current?.paused ?? true) || !(vb.current?.paused ?? true))}
      />
    ) : (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={s.src}
        alt={s.label}
        onLoad={(e) => first && e.currentTarget.naturalWidth && setRatio(e.currentTarget.naturalWidth / e.currentTarget.naturalHeight)}
      />
    );

  const arStyle = (ratio ? { "--ar": String(ratio) } : {}) as React.CSSProperties;

  return (
    <div className="cv" data-testid="compare-viewer">
      <div className="row">
        <div className="row" role="radiogroup" aria-label="Compare mode">
          <Button size="small" role="radio" aria-checked={mode === "side"} variant={mode === "side" ? "primary" : "default"} onClick={() => setMode("side")}>
            Side by side
          </Button>
          <Button size="small" role="radio" aria-checked={mode === "wipe"} variant={mode === "wipe" ? "primary" : "default"} onClick={() => setMode("wipe")}>
            Wipe
          </Button>
        </div>
        {video && (
          <div className="row" role="toolbar" aria-label="Playback">
            <Button size="small" onClick={() => step(-1)} aria-label="Previous frame">
              ◀︎ 1
            </Button>
            <Button size="small" onClick={toggle}>
              {playing ? "Pause" : "Play"}
            </Button>
            <Button size="small" onClick={() => step(1)} aria-label="Next frame">
              1 ▶︎
            </Button>
            <span className="mono small" data-testid="compare-frame">
              Frame {frames[master]} · {timecode(frames[master], master === 0 ? fa : fb)}
            </span>
          </div>
        )}
      </div>

      {mode === "side" ? (
        <div className="cv-side">
          {([a, b] as const).map((s, i) => (
            <div className="cv-pane" key={i} data-testid={`compare-pane-${i === 0 ? "a" : "b"}`} data-frame={s.isVideo ? frames[i] : undefined}>
              <div className="lbl">
                <span>{s.label}</span>
                {s.isVideo && <span className="mono">frame {frames[i]}</span>}
              </div>
              <div className="cv-box" style={arStyle}>
                {media(s, i === 0 ? va : vb, i === 0)}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="cv-pane">
          <div className="lbl">
            <span>
              ◀ {a.label}
              {a.isVideo ? ` · frame ${frames[0]}` : ""}
            </span>
            <span>
              {b.label}
              {b.isVideo ? ` · frame ${frames[1]}` : ""} ▶
            </span>
          </div>
          <div
            className="cv-box cv-wipe"
            ref={box}
            style={arStyle}
            data-testid="wipe"
            onPointerDown={(e) => {
              dragging.current = true;
              e.currentTarget.setPointerCapture(e.pointerId);
              setFromPointer(e);
            }}
            onPointerMove={(e) => dragging.current && setFromPointer(e)}
            onPointerUp={() => (dragging.current = false)}
            onPointerCancel={() => (dragging.current = false)}
          >
            <div data-testid="compare-pane-a" data-frame={a.isVideo ? frames[0] : undefined}>
              {media(a, va, true)}
            </div>
            <div className="cv-top" style={{ clipPath: `inset(0 0 0 ${pos}%)` }} data-testid="compare-pane-b" data-frame={b.isVideo ? frames[1] : undefined}>
              {media(b, vb, false)}
            </div>
            <span className="cv-tag" style={{ left: 8 }}>
              A
            </span>
            <span className="cv-tag" style={{ right: 8 }}>
              B
            </span>
            <button
              type="button"
              className="cv-divider"
              role="slider"
              aria-label="Wipe divider"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pos}
              style={{ left: `${pos}%` }}
              onKeyDown={(e) => {
                if (e.key === "ArrowLeft") setPos((p) => Math.max(0, p - 5));
                else if (e.key === "ArrowRight") setPos((p) => Math.min(100, p + 5));
                else return;
                e.preventDefault();
              }}
            />
          </div>
        </div>
      )}

      {diff && (
        <section aria-label="What differs">
          <h4 className="small muted" style={{ margin: "6px 0" }}>
            What differs
          </h4>
          {diff.length === 0 ? (
            <p className="hint small">Nothing in the lineage differs.</p>
          ) : (
            <dl className="cv-diff" data-testid="compare-diff">
              <dt />
              <dd className="muted">A · {a.label}</dd>
              <dd className="muted">B · {b.label}</dd>
              {diff.map((d) => (
                <div key={d.field} style={{ display: "contents" }} data-field={d.field}>
                  <dt>{FIELD_LABEL[d.field] ?? d.field}</dt>
                  <dd>{show(d.a)}</dd>
                  <dd>{show(d.b)}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
      )}
    </div>
  );
}
