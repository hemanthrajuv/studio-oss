// SPDX-License-Identifier: AGPL-3.0-or-later
// Shots grouped by breakdown scene, in film order, for the Shots table and the Storyboard.

import type { Breakdown, Shot } from "@/lib/preproduction/api";

export interface SceneGroup {
  /** breakdown element id of the scene, or null for shots with no scene */
  id: string | null;
  number: string;
  heading: string;
  shots: Shot[];
}

export function scenesOf(bd: Breakdown | null): { id: string; number: string; heading: string; position: number }[] {
  return (bd?.elements ?? [])
    .filter((e) => e.kind === "scene" && !e.removed)
    .map((e) => ({
      id: e.id,
      number: String((e.data as { id?: unknown }).id ?? e.key),
      heading: String((e.data as { heading?: unknown }).heading ?? ""),
      position: e.position ?? 0,
    }))
    .sort((a, b) => a.position - b.position);
}

/** Group shots (already in film order from the API) by scene, keeping scenes with no shots out. */
export function groupShots(shots: Shot[], bd: Breakdown | null): SceneGroup[] {
  const scenes = scenesOf(bd);
  const known = new Map(scenes.map((s) => [s.id, s]));
  const groups: SceneGroup[] = [];
  for (const s of shots) {
    const key = s.scene_element_id && known.has(s.scene_element_id) ? s.scene_element_id : null;
    let g = groups.find((x) => x.id === key);
    if (!g) {
      const sc = key ? known.get(key)! : null;
      g = { id: key, number: sc?.number ?? "", heading: sc?.heading ?? "No scene", shots: [] };
      groups.push(g);
    }
    g.shots.push(s);
  }
  return groups;
}

export const factorText = (f: Record<string, unknown> | null | undefined): string =>
  Object.entries(f ?? {})
    .filter(([, v]) => v !== 0 && v !== false && v != null)
    .map(([k, v]) => `${k.replace(/_/g, " ")}${typeof v === "number" ? ` +${Math.round(v * 100) / 100}` : ""}`)
    .join(", ");
