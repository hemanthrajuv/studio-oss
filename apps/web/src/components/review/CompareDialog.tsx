// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { api } from "@/lib/api/client";
import type { Compare } from "@/lib/api/review";
import { CompareViewer } from "./CompareViewer";

export interface Ref {
  kind: string;
  id: string;
}

/** The compare viewer as an overlay over the queue or a review page: loads both outputs and their diff. */
export function CompareDialog({ a, b, onClose }: { a: Ref | null; b: Ref | null; onClose: () => void }) {
  const [data, setData] = useState<Compare | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!a || !b) return;
    let live = true;
    setData(null);
    setError(null);
    const q = new URLSearchParams({ a: `${a.kind}:${a.id}`, b: `${b.kind}:${b.id}` });
    api.get<Compare>(`/review/compare?${q}`).then(
      (d) => live && setData(d),
      (e) => live && setError(e instanceof Error ? e.message : "Could not compare them."),
    );
    return () => {
      live = false;
    };
  }, [a, b]);

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);

  if (!a || !b) return null;
  return (
    <div className="cv-dialog" role="dialog" aria-modal="true" aria-label="Compare" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>Compare</h3>
          <Button size="small" onClick={onClose}>
            Close
          </Button>
        </div>
        {error ? (
          <p className="err">{error}</p>
        ) : !data ? (
          <p className="muted small" aria-busy="true">
            Loading…
          </p>
        ) : (
          <CompareViewer
            a={{ label: data.a.label, src: data.a.media?.url, isVideo: data.a.is_video, fps: data.a.fps, duration: data.a.duration }}
            b={{ label: data.b.label, src: data.b.media?.url, isVideo: data.b.is_video, fps: data.b.fps, duration: data.b.duration }}
            diff={data.diff}
          />
        )}
      </div>
    </div>
  );
}
