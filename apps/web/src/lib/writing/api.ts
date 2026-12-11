// SPDX-License-Identifier: AGPL-3.0-or-later
// Writing (development-stages) shapes and calls used by the web app.
// Shapes follow openspec/changes/development-stages/design.md; once the API routes land they are checked
// against the generated schema (src/lib/api/schema.d.ts) by `pnpm typecheck` through the aliases below.

import { api } from "@/lib/api/client";

export type ItemKind = "premise" | "script";
export type ItemStatus = "working" | "empty" | "needs_a_look" | "approved" | "review";
export type VersionRole = "draft" | "revision" | "hand" | "pasted" | "imported";

export interface Person {
  id: string;
  name: string;
}

export interface WorkVersion {
  id: string;
  item_id: string;
  n: number;
  round: number | null;
  role: VersionRole;
  name: string | null;
  body: string;
  changes: string | null;
  by_user: Person | null;
  by_model: boolean;
  model: string | null;
  colour: string | null;
  based_on: Record<string, string>;
  lineage: Record<string, unknown>;
  created_at: string;
  approved: boolean;
  notes?: Note[];
}

export interface WorkVersionSummary extends Omit<WorkVersion, "body" | "lineage" | "notes" | "changes" | "item_id" | "based_on"> {
  critiques?: { id: string; round: number; score: number | null; passed: boolean | null; created_at: string }[];
}

export interface WorkItem {
  id: string;
  kind: ItemKind;
  status: ItemStatus;
  approved_version_id: string | null;
  approved_by?: Person | null;
  approved_at?: string | null;
  latest_version_id: string | null;
  latest_n?: number | null;
  approved_n?: number | null;
  title?: string | null;
  needs_a_look_reason?: string | null;
}

export interface WritingState {
  started: boolean;
  entry: "idea" | "script" | null;
  idea_text: string | null;
  brief: string | null;
  script_round: number;
  items: WorkItem[];
  rounds: { round: number; kind: "draft" | "critique"; version_id: string; critique_id?: string | null; n?: number | null }[];
  chosen_logline?: { id: string; text: string } | null;
}

export interface Estimate {
  action: string;
  cost_usd: number;
  included: boolean;
  model?: string;
  input_chars?: number;
}

export interface Note {
  id: string;
  version_id: string;
  text: string;
  quote: string | null;
  line_from: number | null;
  line_to: number | null;
  by: Person | null;
  at: string;
  done_by_version_id: string | null;
  done_by_n?: number | null;
}

export interface CritiqueNote {
  id: string;
  kind: "false" | "fix" | "gap" | "audit";
  quote: string;
  line_from: number | null;
  line_to: number | null;
  located: boolean;
  issue: string;
  fix: string | null;
  criterion_id: string | null;
}

export interface RubricScore {
  criterion_id: string;
  name?: string;
  score: number;
  reason: string;
  weight?: number;
}

export interface Gap {
  question: string;
  where: string;
  open_on_purpose: boolean;
  what_openness_does?: string | null;
  fill?: string | null;
  kept_fact_id?: string | null;
}

export interface Critique {
  id: string;
  version_id: string;
  round: number;
  body_md: string;
  data: { gaps?: Gap[]; rubric_scores?: RubricScore[]; [k: string]: unknown };
  rubric_id: string;
  rubric_version: string | number;
  pass_mark?: number;
  score: number | null;
  passed: boolean | null;
  notes: CritiqueNote[];
  lineage: Record<string, unknown>;
  created_at: string;
}

export type FactKind = "decided" | "true" | "open";
export type FactStatus = "proposed" | "kept" | "skipped";

export interface Fact {
  id: string;
  text: string;
  kind: FactKind;
  where: string | null;
  source: string | null;
  status: FactStatus;
  origin_type: "version" | "critique" | "hand" | "research";
  origin_id: string | null;
  origin_label?: string | null;
  updated_at: string;
}

export interface FactEvent {
  id: string;
  by: Person | null;
  at: string;
  field: string;
  old: string | null;
  new: string | null;
}

export interface Idea {
  id: string;
  text: string;
  by_user: Person | null;
  by_model: boolean;
  model?: string | null;
  status: "idea" | "kept" | "cut";
  chosen: boolean;
  votes: number;
  voted: boolean;
  created_at: string;
}

export interface IdeaEvent {
  id: string;
  by: Person | null;
  at: string;
  action: "created" | "edited" | "kept" | "cut" | "chosen" | "unchosen" | "voted" | "unvoted" | string;
  old_text: string | null;
  new_text: string | null;
}

export interface DiffLine {
  op: "equal" | "add" | "remove";
  text: string;
  a: number | null;
  b: number | null;
}

export interface ReadingParagraph {
  index: number;
  text: string;
  line_from: number;
  line_to: number;
  kind: string;
}

export interface Reading {
  voice: "browser" | "http";
  job_id: string | null;
  paragraphs: ReadingParagraph[];
  start: number;
}

export interface ReadAloudConfig {
  voice: "browser" | "http";
  read_speed: number;
  min_speed: number;
  max_speed: number;
}

export interface JobRef {
  job_id?: string;
  id?: string;
}

export const jobIdOf = (j: JobRef) => j.job_id ?? j.id ?? "";

/** Project-scoped writing calls. */
export function writingApi(projectId: string) {
  const p = `/projects/${encodeURIComponent(projectId)}`;
  const e = encodeURIComponent;
  return {
    state: () => api.get<WritingState>(`${p}/writing`),
    start: (body: { entry: "idea" | "script"; text: string; brief?: string }) => api.post<WritingState>(`${p}/writing/start`, body),
    setBrief: (brief: string) => api.patch<WritingState>(`${p}/writing/brief`, { brief }),
    estimate: (action: string, versionId?: string) =>
      api.get<Estimate>(`${p}/writing/estimate?action=${e(action)}${versionId ? `&version_id=${e(versionId)}` : ""}`),

    versions: (kind: ItemKind) => api.get<WorkVersionSummary[]>(`${p}/items/${kind}/versions`),
    version: (vid: string) => api.get<WorkVersion>(`${p}/versions/${e(vid)}`),
    handEdit: (kind: ItemKind, body: string, name?: string, notesDone?: string[]) =>
      api.post<WorkVersion>(`${p}/items/${kind}/versions`, { body, name: name || null, notes_done: notesDone ?? [] }),
    rename: (vid: string, name: string | null) => api.patch<WorkVersion>(`${p}/versions/${e(vid)}`, { name }),
    approve: (vid: string, passGate = false) =>
      api.post<WorkItem>(`${p}/versions/${e(vid)}/approve${passGate ? "?pass_gate=true" : ""}`),
    unapprove: (kind: ItemKind) => api.post<WorkItem>(`${p}/items/${kind}/unapprove`),
    diff: (a: string, b: string) => api.get<{ lines: DiffLine[] } | DiffLine[]>(`${p}/versions/${e(a)}/diff/${e(b)}`),
    fountainUrl: (vid: string) => `/api${p}/versions/${e(vid)}/fountain`,
    importFountain: (file: File) => {
      const f = new FormData();
      f.append("file", file);
      return api.upload<WorkVersion>(`${p}/script/import`, f);
    },

    runPremise: (maxCost: number, fromVersionId?: string) =>
      api.post<JobRef>(`${p}/premise/run`, { max_cost_usd: maxCost, from_version_id: fromVersionId }),
    draftScript: (maxCost: number) => api.post<JobRef>(`${p}/script/draft`, { max_cost_usd: maxCost }),
    reviseScript: (versionId: string, maxCost: number) =>
      api.post<JobRef>(`${p}/script/revise`, { from_version_id: versionId, max_cost_usd: maxCost }),
    critique: (vid: string, maxCost: number) => api.post<JobRef>(`${p}/versions/${e(vid)}/critique`, { max_cost_usd: maxCost }),

    notes: (vid: string) => api.get<Note[]>(`${p}/versions/${e(vid)}/notes`),
    addNote: (vid: string, text: string, quote?: string) => api.post<Note>(`${p}/versions/${e(vid)}/notes`, { text, quote }),
    noteDone: (nid: string) => api.post<Note>(`${p}/notes/${e(nid)}/done`),

    getCritique: (cid: string) => api.get<Critique>(`${p}/critiques/${e(cid)}`),
    keepOpen: (cid: string, i: number) =>
      api.post<{ fact_id: string; text: string; kind: FactKind; status: FactStatus }>(`${p}/critiques/${e(cid)}/gaps/${i}/keep-open`),
    critiques: (vid: string) =>
      api.get<{ id: string; version_id: string; round: number; score: number; passed: boolean; created_at: string }[]>(`${p}/versions/${e(vid)}/critiques`),

    facts: () => api.get<Fact[]>(`${p}/facts`),
    addFact: (f: { text: string; kind: FactKind; where?: string; source?: string }) => api.post<Fact>(`${p}/facts`, f),
    patchFact: (fid: string, f: Partial<Pick<Fact, "text" | "kind" | "status" | "where" | "source">>) =>
      api.patch<Fact>(`${p}/facts/${e(fid)}`, f),
    factHistory: (fid: string) => api.get<FactEvent[]>(`${p}/facts/${e(fid)}/history`),

    ideas: () => api.get<Idea[]>(`${p}/ideas`),
    addIdea: (text: string) => api.post<Idea>(`${p}/ideas`, { text }),
    generateIdeas: (count: number, maxCost: number) => api.post<JobRef>(`${p}/ideas/generate`, { count, max_cost_usd: maxCost }),
    patchIdea: (iid: string, f: { text?: string; status?: Idea["status"] }) => api.patch<Idea>(`${p}/ideas/${e(iid)}`, f),
    vote: (iid: string, on: boolean) => api.post<Idea>(`${p}/ideas/${e(iid)}/vote`, { on }),
    choose: (iid: string, chosen = true) => api.post<Idea>(`${p}/ideas/${e(iid)}/choose`, { chosen }),
    ideaHistory: (iid: string) => api.get<IdeaEvent[]>(`${p}/ideas/${e(iid)}/history`),
  };
}

export type WritingApi = ReturnType<typeof writingApi>;

export function money(usd: number): string {
  if (usd < 0.01) return "under a cent";
  return `$${usd.toFixed(2)}`;
}

export function estimateLabel(e: Estimate | null | undefined): string {
  if (!e) return "…";
  if (e.included || e.cost_usd === 0) return "included";
  return `about ${money(e.cost_usd)}`;
}
