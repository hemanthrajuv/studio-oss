// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./takes.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { TakeSummary } from "./api";

// One summary request per project for all the cards on a page; a later mount (back to the storyboard)
// asks again after a few seconds.
const cache = new Map<string, { at: number; p: Promise<Record<string, TakeSummary>> }>();

function summary(projectId: string): Promise<Record<string, TakeSummary>> {
  const hit = cache.get(projectId);
  if (hit && Date.now() - hit.at < 3000) return hit.p;
  const p = api.get<Record<string, TakeSummary>>(`/projects/${encodeURIComponent(projectId)}/takes/summary`).catch(() => ({}));
  cache.set(projectId, { at: Date.now(), p });
  return p;
}

/** A storyboard card's takes line: the chosen take and how many takes the shot has, linked to Takes. */
export function TakesBadge({ projectId, shotId }: { projectId: string; shotId: string }) {
  const [s, setS] = useState<TakeSummary | null>(null);
  useEffect(() => {
    let live = true;
    summary(projectId).then((all) => live && setS(all[shotId] ?? null));
    return () => {
      live = false;
    };
  }, [projectId, shotId]);
  if (!s || (!s.take_count && !s.chosen_take_id)) return null;
  return (
    <Link className="sb-takes" href={`/p/${projectId}/shots/${shotId}/takes`} data-testid="sb-takes">
      {s.chosen_label ? `${s.chosen_label} chosen · ` : ""}
      {s.take_count} take{s.take_count === 1 ? "" : "s"}
    </Link>
  );
}
