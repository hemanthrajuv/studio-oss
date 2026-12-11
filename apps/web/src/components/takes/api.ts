// SPDX-License-Identifier: AGPL-3.0-or-later
// takes-and-edits shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { SignedUrl } from "@/lib/api/types";
import { usePermissions } from "@/lib/session/useCan";

type S = components["schemas"];

export type VideoTake = S["VideoTakeOut"];
export type TakeLineage = S["TakeLineageOut"];
export type Pair = S["PairOut"];
export type ShotTakes = S["ShotTakesOut"];
export type PairQuoted = S["PairQuoted"];
export type AnimateState = S["AnimateOut"];
export type SelectsStarted = S["Started"];
export type ChooseResult = S["ChooseOut"];
export type FrameStarted = S["FrameStarted"];
export type SalvageStarted = S["SalvageStarted"];
export type BatchEdit = S["BatchOut"];
export type BatchQuoted = S["BatchQuoted"];
export type RegionAvailability = S["RegionAvailability"];
export type EditQuoteStarted = S["EditQuoteStarted"];
export type Voice = S["VoiceOut"];
export type VoiceLine = S["LineOut"];
export type MusicCue = S["CueOut"];
export type AudioClip = S["ClipOut"];
export type SoundQuoteStarted = S["SoundQuoteStarted"];
export type BlockingRun = S["BlockingOut"];

/** GET /takes/{id}/salvage: the menu in ladder order, where the order came from, and its warnings. */
export interface SalvageRung {
  op: string;
  label: string;
  why: string;
  free: boolean;
  cost: { kind: "free" | "new_shot" | "quote"; usd: string | null; label: string };
  blocked: { rule: string; reason: string; detail?: unknown }[];
}
export interface SalvageMenu {
  take_id: string;
  rungs: SalvageRung[];
  source: { kind: string; label: string; pack?: string | null; pack_version?: string | null; title?: string | null };
  warnings: string[];
}

/** GET /projects/{pid}/takes/summary: per shot id, the chosen take and how many takes exist. */
export interface TakeSummary {
  take_count: number;
  chosen_take_id: string | null;
  chosen_media_id: string | null;
  chosen_label: string | null;
  chosen_relation: string | null;
}

export const OPEN = new Set(["queued", "running"]);

/** How a derived take was made, as its badge reads. */
export const RELATION_LABEL: Record<string, string> = {
  pair: "pair",
  selects: "selects",
  retrim: "retrim",
  punch_in: "punch-in",
  flip: "flip",
  reseed: "re-seed",
  reroll: "re-roll",
  region_edit: "region edit",
  upscale: "upscale",
};

export const secs = (s: number | null | undefined) => (s === null || s === undefined ? "—" : `${Number(s.toFixed(2))} s`);

// ---- media -----------------------------------------------------------------------------------------
// Signed URLs last an hour; keep each for 50 minutes so a page left open re-signs before expiry.
const cache = new Map<string, { url: string; until: number }>();
const pending = new Map<string, Promise<string>>();

export function signedUrl(id: string): Promise<string> {
  const hit = cache.get(id);
  if (hit && hit.until > Date.now()) return Promise.resolve(hit.url);
  let p = pending.get(id);
  if (!p) {
    p = api
      .get<SignedUrl>(`/assets/${encodeURIComponent(id)}/url`)
      .then((r) => {
        cache.set(id, { url: r.url, until: Date.now() + 50 * 60_000 });
        return r.url;
      })
      .finally(() => pending.delete(id));
    pending.set(id, p);
  }
  return p;
}

/** The signed URL of a stored media id (null while it loads or when there is none). */
export function useMediaUrl(id: string | null | undefined): string | null {
  const [url, setUrl] = useState<{ id: string; url: string } | null>(null);
  useEffect(() => {
    let live = true;
    if (id) signedUrl(id).then((u) => live && setUrl({ id, url: u }), () => live && setUrl(null));
    return () => {
      live = false;
    };
  }, [id]);
  return url && url.id === id ? url.url : null;
}

/**
 * Team members (anyone who can edit, run or choose here) see quotes and lineage; guests and clients
 * see the clip and its state only. null while the answer loads.
 */
export function useTeam(projectId: string): boolean | null {
  const perms = usePermissions(projectId);
  if (!perms) return null;
  return ["content.edit", "generation.run", "takes.edit", "takes.choose", "audio.edit"].some((p) => perms.has(p));
}
