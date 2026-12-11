// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Playable media for every source a timeline uses, from GET /timelines/{id}/media (ed1, a334c17): the 540p
// proxy at the timeline's rate when it exists, else the original, plus thumbnail sprites and waveforms. Guests
// get only their shots' sources. Take labels ("Take 1A") come from the shots' takes (team members only).

import { useEffect, useState, type CSSProperties } from "react";
import { api } from "@/lib/api/client";
import { sourceKey, type TimelineDoc, type TimelineOut } from "@/lib/api/edit";
import type { components } from "@/lib/api/schema";

export type SourceMedia = components["schemas"]["SourceMedia"];
export type Thumbs = components["schemas"]["Thumbs"];
type TimelineMedia = components["schemas"]["TimelineMediaOut"];

export type MediaUrls = Record<string, string | null>;

export interface Media {
  /** sourceKey -> URL to play (proxy first). */
  urls: MediaUrls;
  /** sourceKey -> the API's entry (thumbs, waveform). */
  sources: Record<string, SourceMedia>;
  /** Take id -> its label ("Take 1A"). */
  labels: Record<string, string>;
}

interface ShotTakes {
  takes: { id: string; label: string }[];
}

const KIND_PREFIX: Record<SourceMedia["kind"], string> = { take: "take", asset: "asset", audio_clip: "clip" };

export function useMedia(t: TimelineOut | null, doc: TimelineDoc | null): Media {
  const [media, setMedia] = useState<Media>({ urls: {}, sources: {}, labels: {} });
  const shotIds = doc ? Array.from(new Set(doc.tracks.flatMap((tr) => tr.clips.filter((c) => c.source.type === "take" && c.shot_id).map((c) => c.shot_id!)))).sort() : [];
  const sig = `${t?.id}:${t?.version}:${shotIds.join(",")}`;

  useEffect(() => {
    if (!t || !doc) return;
    let gone = false;
    (async () => {
      const urls: MediaUrls = {};
      const sources: Record<string, SourceMedia> = {};
      try {
        const m = await api.get<TimelineMedia>(`/timelines/${t.id}/media`);
        for (const [id, s] of Object.entries(m.sources)) {
          const key = `${KIND_PREFIX[s.kind]}:${id}`;
          sources[key] = s;
          urls[key] = s.proxy_url ?? s.original_url ?? null;
        }
      } catch {
        /* no media yet: the viewer shows black */
      }
      const labels: Record<string, string> = {};
      await Promise.all(
        shotIds.map(async (sid) => {
          const r = await api.get<ShotTakes>(`/shots/${sid}/takes`).catch(() => null);
          for (const x of r?.takes ?? []) labels[x.id] = x.label;
        }),
      );
      if (!gone) setMedia({ urls, sources, labels });
    })();
    return () => {
      gone = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `sig` names the timeline version and its shots
  }, [sig]);

  return media;
}

/** CSS for one thumbnail out of a sprite: the frame nearest `seconds` into the source, scaled to `height`. */
export function thumbStyle(th: Thumbs, seconds: number, height: number): CSSProperties {
  const i = Math.min(th.count - 1, Math.max(0, Math.floor(seconds / th.every_s)));
  const h = th.h ?? Math.round((th.w * 9) / 16);
  const k = height / h;
  return {
    backgroundImage: `url(${th.url})`,
    backgroundSize: `${th.cols * th.w * k}px ${th.rows * h * k}px`,
    backgroundPosition: `${-(i % th.cols) * th.w * k}px ${-Math.floor(i / th.cols) * h * k}px`,
    backgroundRepeat: "no-repeat",
  };
}

export { sourceKey };
