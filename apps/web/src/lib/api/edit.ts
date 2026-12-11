// SPDX-License-Identifier: AGPL-3.0-or-later
// edit-and-delivery shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api), plus the
// timeline document (`studio.timeline/1`, integer frames) which the API returns as an untyped `doc`.
import type { components } from "./schema";

type S = components["schemas"];

export type TimelineOut = S["TimelineOut"];
export type TimelineVersion = S["TimelineVersionOut"];
export type RenderOut = S["RenderOut"];
export type PresetOut = S["PresetOut"];
export type DeliveryOut = S["DeliveryOut"];
export type DeliveryOutput = S["OutputOut"];
export type CheckItem = S["CheckItem"];
export type Caption = S["Caption"];
export type CaptionsOut = S["CaptionsOut"];
export type ClipNeedsLook = S["ClipNeedsLook"];

export type SourceRef =
  | { type: "take"; take_id: string; version?: number }
  | { type: "asset"; asset_id: string }
  | { type: "audio_clip"; clip_id: string; asset_id: string };

export interface Grade {
  lut_asset_id?: string | null;
  exposure?: number;
  contrast?: number;
  saturation?: number;
  temperature?: number;
}

export interface Clip {
  id: string;
  shot_id?: string | null;
  source: SourceRef;
  src_in: number;
  src_out: number;
  at: number;
  gain_db?: number;
  fade_in?: number;
  fade_out?: number;
  grade?: Grade | null;
  text?: string | null;
  alternates?: SourceRef[];
}

export interface Track {
  id: string;
  kind: "video" | "voice" | "music" | "effects";
  gain_db?: number;
  clips: Clip[];
}

export interface TimelineDoc {
  schema: string;
  fps: [number, number];
  width: number;
  height: number;
  tracks: Track[];
  markers?: unknown[];
}

/** Edit operations (POST /timelines/{id}/edits); the server applies them in order and saves one version. */
export type EditOp =
  | { op: "trim"; clip: string; src_in?: number; src_out?: number; ripple?: boolean }
  | { op: "move"; clip: string; at?: number; before_clip?: string }
  | { op: "split"; clip: string; frame: number }
  | { op: "delete"; clip: string; ripple?: boolean }
  | { op: "set_gain"; clip?: string; track?: string; db: number }
  | { op: "set_fade"; clip: string; in?: number; out?: number };

export const TRACK_LABEL: Record<Track["kind"], string> = { video: "Picture", voice: "Voice", music: "Music", effects: "Effects" };

export const docOf = (t: TimelineOut) => t.doc as unknown as TimelineDoc;
export const fpsOf = (d: Pick<TimelineDoc, "fps">) => d.fps[0] / d.fps[1];
export const clipLen = (c: Pick<Clip, "src_in" | "src_out">) => c.src_out - c.src_in;
export const clipEnd = (c: Clip) => c.at + clipLen(c);
export const trackEnd = (t: Track) => t.clips.reduce((m, c) => Math.max(m, clipEnd(c)), 0);
export const docLength = (d: TimelineDoc) => d.tracks.reduce((m, t) => Math.max(m, trackEnd(t)), 0);
export const picture = (d: TimelineDoc) => d.tracks.find((t) => t.kind === "video") ?? { id: "V1", kind: "video" as const, clips: [] };

/** HH:MM:SS:FF at the timeline's (whole) frame rate, the timecode the viewer shows. */
export function timecode(frame: number, fps: number): string {
  const f = Math.max(0, Math.round(frame));
  const base = Math.round(fps);
  const ff = f % base;
  const s = Math.floor(f / base);
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(Math.floor(s / 3600))}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}:${two(ff)}`;
}

export const seconds = (frames: number, fps: number) => `${(frames / fps).toFixed(1)}s`;

/** The source a clip reads media from, keyed as GET /timelines/{id}/media keys it (take, asset, audio clip). */
export const sourceKey = (s: SourceRef) =>
  s.type === "take" ? `take:${s.take_id}` : s.type === "audio_clip" ? `clip:${s.clip_id}` : `asset:${s.asset_id}`;

/** Clip at a record frame on a track (end exclusive). */
export const clipAt = (t: Track, frame: number) => t.clips.find((c) => c.at <= frame && frame < clipEnd(c)) ?? null;

export const LOUDNESS = (r: Pick<RenderOut, "lufs_i" | "true_peak_db" | "silent">) =>
  r.silent ? "silent" : r.lufs_i == null ? "–" : `${r.lufs_i.toFixed(1)} LUFS · ${r.true_peak_db?.toFixed(1) ?? "–"} dBTP`;
