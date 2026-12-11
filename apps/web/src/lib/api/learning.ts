// SPDX-License-Identifier: AGPL-3.0-or-later
// learning-loop shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import type { components } from "./schema";

type S = components["schemas"];

export type PromptRow = S["PromptRow"];
export type PromptDetail = S["PromptDetail"];
export type PromptVersion = PromptDetail["versions"][number];
export type VersionRef = S["PromptRow"]["live"];
export type PackEntry = S["EntryOut"];
export type PackHit = S["SearchHit"];
export type PackRow = S["PackOut"];

/** A source as packs write it: a citation with an optional link and access date (or a bare string). */
export interface Source {
  title?: string;
  url?: string;
  note?: string;
  accessed?: string;
}

export function sourcesOf(raw: unknown[]): Source[] {
  return raw.map((s) => (typeof s === "string" ? { title: s } : (s as Source)));
}

/** "82%" or "—" when nothing was reviewed yet. */
export function pct(n: number | null | undefined): string {
  return n == null ? "—" : `${Math.round(n * 100)}%`;
}

export const enc = encodeURIComponent;

// --- traces (3.4) ---------------------------------------------------------------------------------------
export type TraceList = S["TraceList"];
export type TraceRow = S["TraceRow"];
export type TraceDetail = S["TraceDetail"];
export type Span = S["SpanOut"];

/** Span kinds as the waterfall legend names them (blue LLM, gold generation, green judge, black person). */
export const KIND_LABEL: Record<string, string> = {
  llm: "LLM",
  generation: "generation",
  judge: "AI judge",
  human: "person",
  step: "step",
};

export function secs(ms: number | null | undefined): string {
  if (ms == null) return "—";
  return ms < 10_000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms / 1000)}s`;
}

/** "$0.018", "$1.60", "free", or "—" when unknown. */
export function usd(x: string | number | null | undefined, digits = 2): string {
  if (x == null || x === "") return "—";
  const n = Number(x);
  if (!Number.isFinite(n)) return "—";
  if (n === 0) return "free";
  return `$${n < 0.1 ? n.toFixed(3) : n.toFixed(digits)}`;
}

// --- feedback (5.3): the cluster routes return plain objects ---------------------------------------------
export type Stage = "flagged" | "suggested" | "candidate" | "evaluated" | "live";
export interface ClusterRow {
  id: string;
  reason: string;
  reason_label: string;
  prompt_key: string | null;
  count: number;
  this_week: number;
  week_share: number;
  stage: Stage;
  live_at: string | null;
  flags_since_live: number;
  candidate_version_id: string | null;
  last_flag_at: string | null;
}
export interface ClusterFlag {
  id: string;
  note: string;
  created_at: string;
  by: { id: string; name: string } | null;
  subject: { kind: string; id: string; project_id: string; shot_id: string | null };
  trace_id: string | null;
  model: string | null;
  prompt_version_id: string | null;
  after_live: boolean;
}
export interface ClusterExample {
  kind: string;
  id: string;
  label: string;
  project_id: string;
  shot_id: string | null;
  media_url: string | null;
  is_video: boolean;
}
export type Suggestion =
  | {
      hidden: false;
      explanation: string;
      proposed_text: string | null;
      entries: { pack: string; entry_id: string; kind: string; title: string }[];
    }
  | { hidden: true; detail: string };
export interface ClusterDetail extends ClusterRow {
  flags: ClusterFlag[];
  examples: ClusterExample[];
  suggestion: Suggestion | null;
}

// --- evals (6.6) ---------------------------------------------------------------------------------------
export interface RubricCriterion {
  key: string;
  name?: string | null;
  how: string;
  weight: number;
  critical?: boolean;
  new?: boolean;
}
export interface Agreement {
  outputs: number;
  agree: number;
  rate: number | null;
}
export interface RubricRow {
  key: string;
  title: string;
  applies_to: string[];
  live: { id: string; label: string; origin: string };
  agreement: Agreement;
}
export interface RubricVersion {
  id: string;
  label: string;
  origin: string;
  status: string;
  read_only: boolean;
  pass_threshold: number;
  why: string | null;
  created_at: string | null;
  base_version_id: string | null;
  criteria: RubricCriterion[];
}
export interface RubricDetail {
  key: string;
  title: string;
  applies_to: string[];
  versions: RubricVersion[];
  agreement: Agreement;
}
export interface EvalSet {
  id: string;
  name: string;
  prompt_key: string | null;
  rubric_key: string | null;
  cases: number;
  origin: "company" | "library";
  read_only: boolean;
}
export interface EvalRun {
  id: string;
  mode?: "compare";
  status: string;
  prompt_key: string;
  project_id: string;
  candidate_version_id: string;
  live_version_id: string;
  rubric_version_id: string;
  eval_set_ref: string;
  cases: number;
  candidate_mean: number | null;
  live_mean: number | null;
  candidate_passed: number | null;
  live_passed: number | null;
  won: boolean | null;
  cost_usd: string | null;
  quote_id: string | null;
  trace_id: string | null;
  created_at: string;
  finished_at: string | null;
  by_criterion: Record<string, { candidate: number | null; live: number | null }>;
  results: { case_id: string; variant: string; score: number | null; passed: boolean | null; media_id: string | null }[];
}
export interface EvalQuote {
  quote_id: string;
  state: string;
  cases: number;
  outputs: number;
  generation_usd: string;
  judge_usd: string;
  total_usd: string;
  gpu_seconds: string;
  warnings: unknown[];
  paid: boolean;
  expires_at: string | null;
  prompt_key: string;
  candidate_version_id: string;
  live_version_id: string;
  rubric_version_id: string;
  eval_set_ref: string;
}

// --- model picks (7.2) ---------------------------------------------------------------------------------
export interface ModelRow {
  model_id: string;
  label: string;
  provider: string;
  benchmark: number | null;
  benchmark_raw: number | null;
  benchmark_name: string | null;
  team_rating: number | null;
  votes: number;
  weight: number | null;
  blended: number | null;
  approval_rate: number | null;
  avg_cost_usd: number | string | null;
  avg_seconds: number | null;
  reason: string;
  skipped: string | null;
}
export interface Ranking {
  scenario: { key: string; label: string };
  scenarios: { key: string; label: string }[];
  kind: string;
  formula: string;
  intended_use: string | null;
  models: ModelRow[];
  suggested: string | null;
  skipped_above: { model_id: string; reason: string }[];
}
export interface ShotPick {
  shot_id: string;
  scenario: { key: string; label: string };
  suggested: ModelRow | null;
  skipped_above: { model_id: string; reason: string }[];
  ranking_url: string;
}
