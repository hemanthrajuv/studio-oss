// SPDX-License-Identifier: AGPL-3.0-or-later
// generation-core shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import type { components, paths } from "./schema";

type S = components["schemas"];

export type CatalogModel = S["ModelOut"];
export type Licence = S["LicenceOut"];
/** Typed from the route: the schema name is prefixed (another SettingsOut exists) and may change. */
export type ModelSettings = paths["/api/settings/models"]["get"]["responses"][200]["content"]["application/json"];
export type ModelSetting = S["SettingOut"];
export type StepSetting = S["StepOut"];
export type Provider = S["ProviderOut"];
export type ProviderAccount = S["AccountOut"];
export type ProviderTest = S["TestOut"];
export type ComfyWorkflow = S["WorkflowOut"];
export type ProjectUsage = S["UsageIO"];
export type Credit = S["CreditOut"];
export type ModelSuggestion = S["Suggestion"];

export const BANDS = ["simple", "medium", "hard"] as const;
export type Band = (typeof BANDS)[number];

/** Steps whose model may also be set per shot complexity band (the shot list suggests it). */
export const BANDED_STEPS = new Set(["video_draft", "video_final"]);

/** A licence's tone for its badge: research-only and non-commercial need a look; barred is bad. */
export function licenceTone(l: Licence): "neutral" | "stamp" | "flag" | "bad" {
  if (l.research_only || l.commercial_use === false) return "flag";
  if (l.barred_territories.length) return "bad";
  if (l.commercial_use) return "stamp";
  return "neutral";
}

export interface Refusal {
  error?: string;
  message?: string;
  [extra: string]: unknown;
}

/**
 * Read a refusal body: a refused setting (422 `{detail: {error, message}}`) or a quote/generation
 * refusal (409 `{detail: "text", error, ...extra}` such as new_quote_id or missing).
 */
export function refusal(body: unknown): Refusal {
  if (!body || typeof body !== "object") return {};
  const b = body as Record<string, unknown>;
  const d = b.detail;
  if (d && typeof d === "object" && !Array.isArray(d)) {
    const o = d as Record<string, unknown>;
    return { ...o, message: String(o.message ?? o.detail ?? "") || undefined } as Refusal;
  }
  if ("error" in b) return { ...b, message: typeof d === "string" ? d : (b.message as string | undefined) } as Refusal;
  return {};
}

// ---- quotes, presets, shot references, keyframes (groups 6-8) ---------------------------------------
export type Quote = S["QuoteOut"];
export type QuoteAccepted = S["AcceptOut"];
export type Presets = S["PresetsOut"];
export type ChipGroup = S["GroupOut"];
export type Chip = S["ChipOut"];
export type ShotRefs = S["RefsOut"];
export type ShotRef = S["RefOut"];
export type Shot = S["ShotOut"];
export type Keyframe = S["KeyframeOut"];
export type KeyframeLineage = S["LineageOut"];
export type QuoteStarted = S["QuoteStarted"];
export type PromptPreview = S["PromptPreview"];

// ---- job monitor (group 9) ----------------------------------------------------------------------
/** A row of GET /projects/{pid}/jobs: the job, its run's cost and the error exactly as reported. */
export type JobRow = S["JobRow"];
/** POST .../jobs/{id}/retry: a new job, or for generation a quote (started when free). */
export type JobRetried = S["RetryOut"];

/** A prompt part as assembled: its text and where it came from (shot, lock, house rule, chip). */
export interface PromptPart {
  text: string;
  source_kind: string;
  source_ref?: Record<string, unknown> | null;
}

/** A lint warning on a prompt part (negation, brand, gaze). */
export interface LintWarning {
  code: string;
  text?: string;
  message: string;
  part?: number | null;
  source_kind?: string | null;
}

export const SOURCE_LABEL: Record<string, string> = {
  shot_plan: "Shot prompt",
  card: "Character card",
  typed: "Typed",
  lock: "Character lock",
  house_rule: "House rule",
  chip: "Chip",
};

/** One priced line of a quote (the API keeps amounts as decimal strings). */
export interface QuoteItem {
  model_id: string;
  provider_id: string;
  operation: string;
  count: number;
  amount_usd: string;
  unit_usd: string;
  gpu_seconds: string;
  basis?: string;
}

/** A licence warning on a quote; `key` is what the acknowledgement names. */
export interface QuoteWarning {
  key: string;
  code: string;
  message: string;
  model_id: string;
  territories?: string[];
}

export interface QuoteBudget {
  set: boolean;
  remaining_usd: number | null;
  remaining_gpu_hours: number | null;
  reserved_usd: number;
  would_exceed: boolean;
  message: string | null;
}

export function money(usd: number | string | null | undefined): string {
  const n = Number(usd ?? 0);
  if (!n) return "free";
  return n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

export function gpuTime(seconds: number | string | null | undefined): string {
  const s = Number(seconds ?? 0);
  if (!s) return "none";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}
