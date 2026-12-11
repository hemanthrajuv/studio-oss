// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import type React from "react";
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState, type ReactNode } from "react";

export interface FramePlayerHandle {
  /** Seek to a frame (video) and pause there. No-op for a still. */
  seekFrame: (n: number) => void;
  frame: () => number | null;
}

export interface FramePlayerProps {
  src: string | null | undefined;
  isVideo: boolean;
  fps?: number | null;
  /** What the media shows, for screen readers. */
  alt: string;
  /** Drawn over the frame, sized exactly to the picture (not the letterbox), so 0..1 coordinates line up. */
  overlay?: ReactNode;
  onFrame?: (frame: number | null) => void;
  caption?: string;
  testId?: string;
}

/** The frame number of a time: frames are canonical, time is derived from fps. */
export function frameAt(t: number, fps: number, duration?: number): number {
  const n = Math.max(0, Math.floor(t * fps + 1e-4));
  // an ended clip sits at exactly its duration, one frame past its last one: hold the last frame
  if (duration && Number.isFinite(duration) && duration > 0) return Math.min(n, Math.max(0, Math.ceil(duration * fps - 1e-4) - 1));
  return n;
}

/** The time to seek to for a frame: the middle of the frame, so decoders never land on the one before. */
export function timeOf(n: number, fps: number): number {
  return (n + 0.5) / fps;
}

export function timecode(frame: number, fps: number): string {
  const f = Math.round(fps) || 24;
  const total = Math.floor(frame / f);
  const ff = String(frame % f).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  const mm = String(Math.floor(total / 60)).padStart(2, "0");
  return `${mm}:${ss}:${ff}`;
}

/**
 * A still or a video in a dark stage. The inner frame box takes the media's own aspect ratio, so an
 * overlay at inset 0 covers exactly the picture at any size. Videos get play/pause, frame stepping
 * (arrow keys too), a frame counter and a timecode.
 */
export const FramePlayer = forwardRef<FramePlayerHandle, FramePlayerProps>(function FramePlayer(
  { src, isVideo, fps, alt, overlay, onFrame, caption, testId },
  ref,
) {
  const video = useRef<HTMLVideoElement>(null);
  const [ratio, setRatio] = useState<number | null>(null);
  const [frame, setFrame] = useState<number | null>(isVideo ? 0 : null);
  const [playing, setPlaying] = useState(false);
  const [last, setLast] = useState<number | null>(null);
  const rate = fps || 24;
  const onFrameRef = useRef(onFrame);
  onFrameRef.current = onFrame;

  const report = useCallback(() => {
    const v = video.current;
    if (!v) return;
    const n = frameAt(v.currentTime, rate, v.duration);
    setFrame(n);
    onFrameRef.current?.(n);
  }, [rate]);

  // Follow playback frame by frame (requestVideoFrameCallback where the browser has it).
  useEffect(() => {
    const v = video.current;
    if (!v || !isVideo) return;
    let handle = 0;
    let raf = 0;
    const hasRvfc = "requestVideoFrameCallback" in v;
    const tick = () => {
      report();
      if (hasRvfc) handle = v.requestVideoFrameCallback(tick);
      else raf = requestAnimationFrame(tick);
    };
    tick();
    return () => {
      if (hasRvfc && handle) v.cancelVideoFrameCallback(handle);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [isVideo, report, src]);

  const seekFrame = useCallback(
    (n: number) => {
      const v = video.current;
      if (!v) return;
      v.pause();
      const max = last ?? Number.MAX_SAFE_INTEGER;
      const target = Math.min(Math.max(0, n), max);
      v.currentTime = timeOf(target, rate);
      setFrame(target);
      onFrameRef.current?.(target);
    },
    [last, rate],
  );

  useImperativeHandle(ref, () => ({ seekFrame, frame: () => frame }), [seekFrame, frame]);

  const step = (d: number) => seekFrame((frame ?? 0) + d);
  const toggle = () => {
    const v = video.current;
    if (!v) return;
    if (v.paused) void v.play();
    else v.pause();
  };

  return (
    <div className="rv-player" data-testid={testId}>
      <div className="rv-stage">
        <div
          className="rv-frame"
          style={ratio ? ({ "--ar": String(ratio) } as React.CSSProperties) : undefined}
          data-frame={frame ?? undefined}
        >
          {!src ? (
            <span className="rv-blank">No picture yet.</span>
          ) : isVideo ? (
            <video
              ref={video}
              src={src}
              muted
              playsInline
              preload="auto"
              aria-label={alt}
              onLoadedMetadata={(e) => {
                const v = e.currentTarget;
                if (v.videoWidth && v.videoHeight) setRatio(v.videoWidth / v.videoHeight);
                if (Number.isFinite(v.duration)) setLast(Math.max(0, Math.ceil(v.duration * rate) - 1));
                report();
              }}
              onSeeked={report}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onEnded={() => setPlaying(false)}
            />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={src}
              alt={alt}
              onLoad={(e) => {
                const i = e.currentTarget;
                if (i.naturalWidth && i.naturalHeight) setRatio(i.naturalWidth / i.naturalHeight);
              }}
            />
          )}
          {src && overlay}
          {caption && <span className="edge-num">{caption}</span>}
        </div>
      </div>
      {isVideo && src && (
        <div
          className="rv-controls row"
          role="toolbar"
          aria-label="Playback"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "ArrowRight") step(1);
            else if (e.key === "ArrowLeft") step(-1);
            else if (e.key === " ") toggle();
            else return;
            e.preventDefault();
          }}
        >
          <button type="button" className="btn small" onClick={() => step(-1)} aria-label="Previous frame">
            ◀︎ 1
          </button>
          <button type="button" className="btn small" onClick={toggle}>
            {playing ? "Pause" : "Play"}
          </button>
          <button type="button" className="btn small" onClick={() => step(1)} aria-label="Next frame">
            1 ▶︎
          </button>
          <span className="mono small" data-testid="frame-number" aria-label="Frame">
            Frame {frame ?? 0}
          </span>
          <span className="mono small muted">{timecode(frame ?? 0, rate)}</span>
        </div>
      )}
    </div>
  );
});
