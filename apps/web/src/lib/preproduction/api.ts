// SPDX-License-Identifier: AGPL-3.0-or-later
// Pre-production (preproduction-and-references) shapes and calls used by the web app: breakdown, cards,
// library and locks, shots and storyboard, music grid. Routes that declare a response model are typed from
// the generated schema (src/lib/api/schema.d.ts); routes that answer plain dicts are typed here from the
// API code (studio/preproduction/**), and each such type names the function that builds it.

import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { Estimate, JobRef, Note } from "@/lib/writing/api";

type S = components["schemas"];
export type MusicTrack = S["TrackOut"];
export type TrackStarted = S["TrackStarted"];
export type BeatGrid = S["GridOut"];
export type SnapResult = S["SnapOut"];

const enc = encodeURIComponent;

// ---------------------------------------------------------------- breakdown

export type ElementKind = "scene" | "beat" | "character" | "location" | "prop";

export interface Beat {
  id: string;
  shown: string;
  said: string;
  music: string;
  conveys: string;
  moves_forward: string;
  iconic_frame: string;
  seconds: number;
  script_lines?: [number, number] | null;
}

export interface Scene {
  id: string;
  heading: string;
  int_ext?: string;
  time?: string;
  location?: string;
  title?: string;
  summary?: string;
  characters?: string[];
  script_lines?: [number, number] | null;
  beats: Beat[];
}

export interface Act {
  id: string;
  title: string;
  purpose?: string;
  scenes: Scene[];
}

export interface CastMember {
  name: string;
  role?: string;
  tracked?: boolean;
  description?: string;
  first_line?: number | null;
}

export interface Place {
  name: string;
  description?: string;
  first_line?: number | null;
}

export interface Prop {
  name: string;
  why?: string;
  first_line?: number | null;
}

export interface Budgets {
  runtime_seconds?: number;
  tracked_faces?: number;
  vo_share_percent?: number;
  thesis_lines?: number;
  longest_despair_chain?: number;
  notes?: string;
}

export interface Counts {
  runtime_seconds: number;
  tracked_faces: number;
  vo_share_percent: number;
  scenes: number;
  beats: number;
  cast: number;
  locations: number;
  props: number;
}

export interface BreakdownData {
  logline?: string;
  acts: Act[];
  cast: CastMember[];
  locations: Place[];
  props: Prop[];
  budgets?: Budgets;
  audit?: string[];
}

/** breakdown/routes.py `_version` */
export interface BreakdownVersion {
  id: string;
  n: number;
  role: string;
  by_model: boolean;
  by_user_id: string | null;
  changes: string | null;
  created_at: string | null;
  based_on: Record<string, string> | null;
  data: BreakdownData | null;
  body: string;
}

/** breakdown/service.py `element_out` */
export interface Element {
  id: string;
  kind: ElementKind;
  key: string;
  parent_key: string | null;
  position: number | null;
  data: Record<string, unknown>;
  overridden: string[];
  origin: "model" | "you";
  removed: boolean;
  asset_id: string | null;
  script_version_id: string | null;
  line_start: number | null;
  line_end: number | null;
  first_version: number | null;
  last_version: number | null;
}

export type BreakdownStatus = "empty" | "working" | "review" | "approved" | "needs_a_look";

/** GET /projects/{pid}/breakdown (breakdown/routes.py `get_breakdown`) */
export interface Breakdown {
  item_id: string | null;
  status: BreakdownStatus;
  needs_a_look_reason: string | null;
  approved_version_id: string | null;
  version: BreakdownVersion | null;
  elements: Element[];
  budgets: Budgets | null;
  counts: Counts | null;
  audit: string[];
  script_version_id: string | null;
}

export interface ElementChange {
  element: Element;
  version: BreakdownVersion;
}

/** Version rows of GET /items/{kind}/versions (writing/routes.py `version_row`). */
export interface VersionRow {
  id: string;
  n: number;
  role: string;
  name?: string | null;
  by_model: boolean;
  by_user?: { id: string; name: string } | null;
  created_at: string;
  approved: boolean;
}

// ---------------------------------------------------------------- cards, library, locks (generated)

export type CardRow = S["CardOut"];
export type CardsList = S["CardsOut"];
export type CardVersion = S["CardVersionOut"];
export type CardDetail = S["CardDetail"];
export type AssetKind = "character" | "location" | "prop";
export type LibraryAsset = S["LibraryAssetOut"];
export type LibraryAssetDetail = S["LibraryAssetDetail"];
export type CharacterLock = S["LockOut"];
export type LockTest = S["LockTestOut"];
export type { Note };
export type Reference = S["ReferenceOut"];
export type ResearchRun = S["RunOut"];
export type GateD = S["GateDOut"];

// ---------------------------------------------------------------- shots

export type Shot = S["ShotOut"];
export type ShotRevision = S["RevisionOut"];
export type ShotChanged = S["ShotChanged"];
export type ShotOrder = S["OrderOut"];
export type ShotPlan = S["PlanOut"];

export const secs = (v: unknown): number => (typeof v === "number" ? v : Number(v ?? 0));

// ---------------------------------------------------------------- calls

export function preproApi(projectId: string) {
  const p = `/projects/${enc(projectId)}`;
  return {
    // breakdown
    breakdown: () => api.get<Breakdown>(`${p}/breakdown`),
    breakdownEstimate: () => api.get<Estimate>(`${p}/writing/estimate?action=breakdown`),
    runBreakdown: (maxCost: number) => api.post<JobRef>(`${p}/breakdown/runs`, { max_cost_usd: maxCost }),
    addElement: (kind: ElementKind, data: Record<string, unknown>, parentKey?: string | null) =>
      api.post<ElementChange>(`${p}/breakdown/elements`, { kind, data, parent_key: parentKey ?? null }),
    editElement: (eid: string, data: Record<string, unknown>) =>
      api.patch<ElementChange>(`${p}/breakdown/elements/${enc(eid)}`, { data }),
    relinkElement: (eid: string, assetId: string | null) =>
      api.patch<ElementChange>(`${p}/breakdown/elements/${enc(eid)}`, { asset_id: assetId }),
    removeElement: (eid: string) => api.del<ElementChange>(`${p}/breakdown/elements/${enc(eid)}`),
    breakdownVersions: () => api.get<VersionRow[]>(`${p}/breakdown/versions`),
    version: <T = BreakdownVersion>(vid: string) => api.get<T>(`${p}/versions/${enc(vid)}`),
    approve: (vid: string, passGate = false) =>
      api.post<{ gate?: { passed: boolean; detail?: string } | null }>(`${p}/versions/${enc(vid)}/approve${passGate ? "?pass_gate=true" : ""}`),

    // cards
    cards: () => api.get<CardsList>(`${p}/cards`),
    setupCards: () => api.post<CardsList>(`${p}/cards/setup`),
    card: (key: string) => api.get<CardDetail>(`${p}/cards/${enc(key)}`),
    cardEstimate: (key: string, fromVersionId?: string) =>
      api.get<Estimate>(`${p}/cards/${enc(key)}/estimate${fromVersionId ? `?from_version_id=${enc(fromVersionId)}` : ""}`),
    draftCard: (key: string, maxCost: number, fromVersionId?: string) =>
      api.post<JobRef>(`${p}/cards/${enc(key)}/drafts`, { max_cost_usd: maxCost, from_version_id: fromVersionId ?? null }),
    notes: (vid: string) => api.get<Note[]>(`${p}/versions/${enc(vid)}/notes`),
    addNote: (vid: string, text: string) => api.post<Note>(`${p}/versions/${enc(vid)}/notes`, { text }),
    editCard: (key: string, body: string) => api.post<CardVersion>(`${p}/cards/${enc(key)}/versions`, { body }),

    // shots
    shots: () => api.get<Shot[]>(`${p}/shots`),
    shotsFromCards: () => api.post<S["FromCardsOut"]>(`${p}/shots/from-cards`),
    orderShots: (sceneElementId: string | null, shotIds: string[]) =>
      api.post<ShotOrder>(`${p}/shots/order`, { scene_element_id: sceneElementId, shot_ids: shotIds }),
    orderScenes: (sceneIds: string[]) => api.post<ShotOrder>(`${p}/scenes/order`, { scene_ids: sceneIds }),

    // music grid
    addTrack: (mediaId: string, title: string, timeSignature: "4/4" | "3/4") =>
      api.post<TrackStarted>(`${p}/music-tracks`, { media_id: mediaId, title, time_signature: timeSignature }),
    track: (tid: string) => api.get<MusicTrack>(`/music-tracks/${enc(tid)}`),
    grid: () => api.get<BeatGrid>(`${p}/beat-grid`),
    setGrid: (trackId: string | null, offset: number) => api.put<BeatGrid>(`${p}/beat-grid`, { track_id: trackId, offset_s: offset }),
    snap: (to: "bars" | "beats") => api.post<SnapResult>(`${p}/beat-grid/snap`, { to }),
    undoSnap: () => api.post<SnapResult>(`${p}/beat-grid/snap/undo`),

    // files
    upload: (file: File) => {
      const f = new FormData();
      f.append("file", file);
      return api.upload<S["AssetOut"]>(`${p}/assets`, f);
    },
    mediaUrl: (mediaId: string) => api.get<S["MediaUrl"]>(`/assets/${enc(mediaId)}/url`),
  };
}

export type PreproApi = ReturnType<typeof preproApi>;

export function shotRoutes(projectId: string, shotId: string) {
  const sh = `/shots/${enc(shotId)}`;
  return {
    get: () => api.get<Shot>(sh),
    patch: (f: Partial<Shot>) => api.patch<ShotChanged>(sh, f),
    revisions: () => api.get<ShotRevision[]>(`${sh}/revisions`),
    split: (actions?: string[]) => api.post<S["SplitOut"]>(`${sh}/split`, actions ? { actions } : {}),
    plan: () => api.get<ShotPlan>(`${sh}/plan`),
    acceptPlan: (fields?: string[]) => api.post<ShotChanged>(`${sh}/plan/accept`, fields ? { fields } : {}),
    dismissPlan: () => api.post<ShotChanged>(`${sh}/plan/dismiss`),
    boardFrame: (mediaId: string | null) => api.post<ShotChanged>(`${sh}/board-frame`, { media_id: mediaId }),
    href: `/p/${enc(projectId)}/shots/${enc(shotId)}`,
  };
}

/** The asset library (company-wide and per project) and character locks. */
export const libraryApi = {
  list: (f: { kind?: AssetKind; tag?: string; scope?: "company" | "project"; q?: string; projectId?: string; archived?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (f.kind) qs.set("kind", f.kind);
    if (f.tag) qs.set("tag", f.tag);
    if (f.scope) qs.set("scope", f.scope);
    if (f.q) qs.set("q", f.q);
    if (f.projectId) qs.set("project_id", f.projectId);
    if (f.archived) qs.set("include_archived", "true");
    const q = qs.toString();
    return api.get<LibraryAsset[]>(`/library/assets${q ? `?${q}` : ""}`);
  },
  get: (id: string, projectId?: string) =>
    api.get<LibraryAssetDetail>(`/library/assets/${enc(id)}${projectId ? `?project_id=${enc(projectId)}` : ""}`),
  create: (kind: AssetKind, name: string, projectId: string | null, tags: string[] = []) =>
    api.post<LibraryAsset>(`/library/assets`, { kind, name, tags, project_id: projectId }),
  patch: (id: string, f: { name?: string; tags?: string[]; cover_media_id?: string | null; archived?: boolean }) =>
    api.patch<LibraryAsset>(`/library/assets/${enc(id)}`, f),
  addState: (id: string, state: string) => api.post<LibraryAsset>(`/library/assets/${enc(id)}/states`, { state }),
  use: (projectId: string, id: string) => api.post<LibraryAsset>(`/projects/${enc(projectId)}/assets/${enc(id)}`),
  promote: (id: string) => api.post<LibraryAsset>(`/library/assets/${enc(id)}/promote`),
  locks: (id: string) => api.get<CharacterLock[]>(`/library/assets/${enc(id)}/locks`),
  newLock: (id: string, descriptor: string, plateMediaId: string | null) =>
    api.post<CharacterLock>(`/library/assets/${enc(id)}/locks`, { descriptor, plate_media_id: plateMediaId }),
  testImage: (lockId: string, idx: number, mediaId: string) =>
    api.post<CharacterLock>(`/locks/${enc(lockId)}/tests/${idx}/image`, { media_id: mediaId }),
  verdict: (lockId: string, idx: number, verdict: "pass" | "fail", note?: string) =>
    api.post<CharacterLock>(`/locks/${enc(lockId)}/tests/${idx}/verdict`, { verdict, note: note ?? null }),
};

/** References (research findings and hand-added pictures), research runs and Gate D. */
export function referencesApi(projectId: string) {
  const p = `/projects/${enc(projectId)}`;
  return {
    list: (f: { status?: "proposed" | "kept" | "skipped"; assetId?: string; shotId?: string; board?: boolean } = {}) => {
      const qs = new URLSearchParams();
      if (f.status) qs.set("status", f.status);
      if (f.assetId) qs.set("asset_id", f.assetId);
      if (f.shotId) qs.set("shot_id", f.shotId);
      if (f.board) qs.set("board", "true");
      const q = qs.toString();
      return api.get<Reference[]>(`${p}/references${q ? `?${q}` : ""}`);
    },
    add: (body: { origin: "upload" | "paste" | "link"; media_id?: string; url?: string; asset_id?: string | null; title?: string; note?: string; take?: string }) =>
      api.post<Reference>(`${p}/references`, body),
    patch: (id: string, f: { status?: "proposed" | "kept" | "skipped"; title?: string; take?: string; note?: string; tags?: string[] }) =>
      api.patch<Reference>(`/references/${enc(id)}`, f),
    link: (id: string, kind: "asset" | "shot", targetId: string) => api.post<Reference>(`/references/${enc(id)}/links`, { target_kind: kind, target_id: targetId }),
    runs: (assetId?: string) => api.get<ResearchRun[]>(`${p}/research${assetId ? `?asset_id=${enc(assetId)}` : ""}`),
    estimate: (assetId: string, steer: string) =>
      api.get<Estimate>(`${p}/research/estimate?asset_id=${enc(assetId)}&steer=${encodeURIComponent(steer)}`),
    research: (assetId: string, steer: string) => api.post<S["ResearchStarted"]>(`${p}/research`, { asset_id: assetId, steer }),
    gate: () => api.get<GateD>(`${p}/gates/references`),
  };
}

/** Upload a picture to a project (media assets) and return its id. */
export async function uploadTo(projectId: string, file: File): Promise<S["AssetOut"]> {
  return preproApi(projectId).upload(file);
}

/** Film time as m:ss.s */
export function clock(s: number): string {
  const m = Math.floor(s / 60);
  const r = s - m * 60;
  return `${m}:${r < 10 ? "0" : ""}${r.toFixed(1)}`;
}
