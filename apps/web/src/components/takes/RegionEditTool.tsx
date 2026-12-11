// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useRef, useState, type PointerEvent } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type Quote } from "@/lib/api/generation";
import { uploadTo } from "@/lib/preproduction/api";
import { useMediaUrl, type EditQuoteStarted, type RegionAvailability, type VideoTake } from "./api";

/**
 * Region edit: brush a mask on a frame and/or mark a time range, write the fix, and quote it. Offered only
 * when the project's region edit model supports it; otherwise shown disabled with the reason.
 */
export function RegionEditTool({
  projectId,
  take,
  canRun,
  onClose,
  onQuote,
  onStarted,
}: {
  projectId: string;
  take: VideoTake;
  canRun: boolean;
  onClose: () => void;
  onQuote: (q: Quote) => void;
  onStarted: () => void;
}) {
  const say = useToast();
  const url = useMediaUrl(take.media_id);
  const [avail, setAvail] = useState<RegionAvailability | null>(null);
  const [useMask, setUseMask] = useState(true);
  const [useRange, setUseRange] = useState(true);
  const d = take.duration_s ?? 0;
  const [t0, setT0] = useState(0);
  const [t1, setT1] = useState(Math.min(d, 0.5));
  const [instruction, setInstruction] = useState("");
  const [painted, setPainted] = useState(false);
  const [busy, setBusy] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drawing = useRef(false);

  useEffect(() => {
    let live = true;
    const q = new URLSearchParams();
    if (useMask) q.set("mask", "true");
    if (useRange) q.set("time_range", "true");
    api.get<RegionAvailability>(`/takes/${take.id}/region-edit?${q}`).then(
      (a) => live && setAvail(a),
      () => live && setAvail({ available: false, reason: "Could not check the region edit model.", model_id: null, flags: null, capable_models: [] }),
    );
    return () => {
      live = false;
    };
  }, [take.id, useMask, useRange]);

  // The mask canvas works at the take's own pixel size, so the PNG lines up with the video.
  const w = take.width ?? 640;
  const h = take.height ?? 360;
  const paint = (e: PointerEvent<HTMLCanvasElement>) => {
    const c = canvas.current;
    if (!c || !drawing.current) return;
    const box = c.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * c.width;
    const y = ((e.clientY - box.top) / box.height) * c.height;
    const g = c.getContext("2d");
    if (!g) return;
    g.fillStyle = "rgba(255,255,255,1)";
    g.beginPath();
    g.arc(x, y, Math.max(2, c.width / 14), 0, Math.PI * 2);
    g.fill();
    setPainted(true);
  };
  const clear = () => {
    const c = canvas.current;
    c?.getContext("2d")?.clearRect(0, 0, c.width, c.height);
    setPainted(false);
  };
  const seekTo = (s: number) => {
    if (video.current) video.current.currentTime = Math.min(s, d);
  };

  /** The painted area as a black-and-white PNG: white is the region to change. */
  const maskPng = async (): Promise<File> => {
    const c = canvas.current!;
    const out = document.createElement("canvas");
    out.width = c.width;
    out.height = c.height;
    const g = out.getContext("2d")!;
    g.fillStyle = "#000";
    g.fillRect(0, 0, out.width, out.height);
    g.drawImage(c, 0, 0);
    const blob: Blob = await new Promise((res, rej) => out.toBlob((b) => (b ? res(b) : rej(new Error("mask"))), "image/png"));
    return new File([blob], `mask-take-${take.n}.png`, { type: "image/png" });
  };

  const quote = async () => {
    setBusy(true);
    try {
      const body: Record<string, unknown> = { instruction: instruction.trim(), via: "app" };
      if (useMask) body.mask_media_id = (await uploadTo(projectId, await maskPng())).id;
      if (useRange) {
        body.t0 = t0;
        body.t1 = t1;
      }
      const r = await api.post<EditQuoteStarted>(`/takes/${take.id}/region-edit/quote`, body);
      if (r.started) {
        say("Region edit queued.");
        onStarted();
      } else onQuote(r.quote);
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      say(r.message ?? (e instanceof Error ? e.message : "Could not quote the region edit."), { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const off = !avail?.available;
  const ready = instruction.trim() && (useMask ? painted : true) && (useRange ? t1 > t0 : true) && (useMask || useRange);

  return (
    <section className="drawer" aria-label="Region edit" data-testid="region-edit">
      <header>
        <h3>Region edit · take {take.n}{take.slot ?? ""}</h3>
        <Button size="small" variant="quiet" onClick={onClose}>
          Close
        </Button>
      </header>
      {avail && !avail.available && (
        <p className="quote-warn" role="status" data-testid="region-unavailable">
          {avail.reason}
        </p>
      )}
      {avail?.available && avail.model_id && <p className="small muted">With {avail.model_id}. The original take is kept.</p>}
      <fieldset disabled={off || !canRun} style={{ border: 0, padding: 0, margin: 0 }}>
        <div className="row small" style={{ margin: "8px 0" }}>
          <label className="row">
            <input type="checkbox" checked={useMask} onChange={(e) => setUseMask(e.target.checked)} /> An area (brush it on the frame)
          </label>
          <label className="row">
            <input type="checkbox" checked={useRange} onChange={(e) => setUseRange(e.target.checked)} /> A time range
          </label>
        </div>
        {useMask && (
          <>
            <div className="region-stage">
              {url ? <video ref={video} src={url} muted playsInline preload="auto" aria-label="Frame to mask" /> : <span className="blankframe">Loading…</span>}
              <canvas
                ref={canvas}
                width={w}
                height={h}
                aria-label="Mask: brush the area to change"
                onPointerDown={(e) => {
                  drawing.current = true;
                  (e.target as HTMLCanvasElement).setPointerCapture(e.pointerId);
                  paint(e);
                }}
                onPointerMove={paint}
                onPointerUp={() => (drawing.current = false)}
              />
            </div>
            <div className="row small" style={{ marginTop: 6 }}>
              <Button size="small" variant="quiet" onClick={clear} disabled={!painted}>
                Clear mask
              </Button>
              <span className="muted">{painted ? "Area marked." : "Nothing brushed yet."}</span>
            </div>
          </>
        )}
        <div className="region-form">
          {useRange && (
            <>
              <span>From</span>
              <span>
                <input type="number" aria-label="Region from" step={0.05} min={0} max={d} value={t0} onChange={(e) => (setT0(Number(e.target.value)), seekTo(Number(e.target.value)))} /> s to{" "}
                <input type="number" aria-label="Region to" step={0.05} min={0} max={d} value={t1} onChange={(e) => setT1(Number(e.target.value))} /> s
              </span>
            </>
          )}
          <span>Fix</span>
          <input type="text" className="note" aria-label="What to fix" placeholder="five fingers, gloved" value={instruction} onChange={(e) => setInstruction(e.target.value)} />
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <Button variant="primary" busy={busy} disabled={!ready} onClick={() => void quote()}>
            Get quote
          </Button>
        </div>
      </fieldset>
    </section>
  );
}
