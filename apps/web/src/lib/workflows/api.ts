// SPDX-License-Identifier: AGPL-3.0-or-later
// workflows web (3.3, 4.7): the shapes the workflows API returns. Its routes answer plain dicts, so the
// generated schema carries only the request models; these types follow apps/api/studio/workflows
// (templates.py, registry.py, runner.py) as of st-wf1's 3f9c054..0b03ef1.

import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type GateType = "none" | "human" | "judge";

export interface Gate {
  type: GateType;
  rubric_id?: string | null;
  rubric_version_id?: string | null;
  pass_score?: number | null;
  stage_gate?: string | null;
}

export interface StepDef {
  key: string;
  kind: string;
  title?: string | null;
  prompt?: { prompt_id: string; pin_version?: string | null } | null;
  model?: string | null;
  after: string[];
  inputs: Record<string, string>;
  gate: Gate;
  settings?: Record<string, unknown>;
}

export interface Definition {
  schema: "studio.workflow/1";
  steps: StepDef[];
  defaults?: { max_rounds?: number };
}

export interface TemplateVersion {
  version: number;
  id: string | null;
  definition: Definition;
  note?: string | null;
  created_at?: string | null;
  created_by?: string | null;
}

export interface Template {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  latest_version: number;
  version_count: number;
  source_template_id: string | null;
  source_version: number | null;
  archived: boolean;
  updated_at: string | null;
}

export interface TemplateDetail extends Template {
  versions: TemplateVersion[];
}

export interface StepKind {
  name: string;
  title: string;
  description: string;
  inputs: { name: string; accepts: string[]; required: boolean; project_sources: string[]; description: string }[];
  output_type: string;
  paid: boolean;
  permission: string;
  prompt_kinds: string[];
  model_kind: "text" | "image" | null;
  /** The models this kind takes ([] when it takes none); validation checks against the same list (1990e2c). */
  models: string[];
}

export interface Problem {
  step: string | null;
  field: string | null;
  problem: string;
}

export interface Diff {
  added: string[];
  removed: string[];
  changed: { key: string; fields: Record<string, { from: unknown; to: unknown }> }[];
  order_changed: boolean;
}

export interface DraftResult {
  valid: boolean;
  definition: Definition | null;
  diff: Diff | null;
  problems: Problem[];
  attempts: number;
}

export interface QuoteLine {
  step: string;
  kind: string;
  paid: boolean;
  per_round_usd: number;
  rounds: number;
  max_usd: number;
}

export interface RunQuote {
  template_id: string;
  version: number;
  lines: QuoteLine[];
  total_usd: number;
  max_rounds: number;
  paid: boolean;
  at: string;
}

export type RunState = "running" | "waiting_review" | "paused" | "succeeded" | "failed" | "cancelled";
export type PauseReason = "round_cap" | "budget" | "permission" | "needs_human" | "by_person" | "step_failed";

export interface Round {
  id: string;
  round: number;
  state: string;
  output: { type: string; id: string; version?: number | null } | null;
  judge_score: number | null;
  judge_reasons: { reasons?: string[]; notes?: string; error?: string; rubric?: string | null } | null;
  judge_advisory: boolean | null;
  needs_look: boolean | null;
  model: string | null;
  cost_usd: number;
  /** The step's job (the API names it trace_id); its trace is GET /jobs/{id}/trace. */
  trace_id: string | null;
  job_id: string | null;
  step_job_id: string | null;
  revision_notes: string[];
  error: string | null;
  started_at: string | null;
  ended_at: string | null;
}

export interface RunStep {
  key: string;
  kind: string;
  title: string;
  gate: Gate;
  state: string;
  rounds: Round[];
}

export interface RunSummary {
  id: string;
  project_id: string;
  template_ref: string;
  template_version: number;
  template_name: string;
  mode: "draft" | "reviewed";
  state: RunState;
  pause_reason: PauseReason | null;
  pause_detail: string | null;
  max_rounds: number;
  budget_usd: number;
  spent_usd: number;
  started_by: string | null;
  created_at: string | null;
  ended_at: string | null;
}

export interface RunDetail extends RunSummary {
  definition: Definition;
  quote: RunQuote | null;
  steps: RunStep[];
}

type JobOut = components["schemas"]["JobOut"];

const enc = encodeURIComponent;

export const workflows = {
  kinds: () => api.get<StepKind[]>("/workflow-step-kinds"),
  templates: () => api.get<Template[]>("/workflow-templates"),
  template: (id: string) => api.get<TemplateDetail>(`/workflow-templates/${enc(id)}`),
  clone: (id: string, version: number) => api.post<TemplateDetail>("/workflow-templates", { source_id: id, source_version: version }),
  create: (name: string, definition: Definition, note?: string) => api.post<TemplateDetail>("/workflow-templates", { name, definition, note }),
  save: (id: string, base: number, definition: Definition, note: string) =>
    api.post<TemplateVersion & { template_id: string }>(`/workflow-templates/${enc(id)}/versions`, { base_version: base, definition, note }),
  draft: (description: string, start: { template_id: string; version: number } | null) =>
    api.post<JobOut>("/workflow-templates/draft", { description, start_from: start }),
  quote: (projectId: string, templateId: string, version: number, maxRounds: number) =>
    api.post<RunQuote>(`/projects/${projectId}/workflow-runs/quote`, { template_id: templateId, version, max_rounds: maxRounds }),
  start: (projectId: string, body: { template_id: string; version: number; mode: string; max_rounds: number; budget_usd: number; accept_quote: boolean }) =>
    api.post<RunSummary>(`/projects/${projectId}/workflow-runs`, body),
  runs: (projectId: string) => api.get<RunSummary[]>(`/projects/${projectId}/workflow-runs`),
  run: (id: string) => api.get<RunDetail>(`/workflow-runs/${id}`),
  control: (id: string, what: "pause" | "resume" | "cancel") => api.post<RunSummary>(`/workflow-runs/${id}/${what}`, {}),
  budget: (id: string, budget: number) => api.post<RunSummary>(`/workflow-runs/${id}/budget`, { budget_usd: budget, accept_quote: true }),
};

export const PAUSE_LABEL: Record<PauseReason, string> = {
  round_cap: "Round cap reached",
  budget: "Budget reached",
  permission: "Not allowed",
  needs_human: "Waiting for a person",
  by_person: "Paused by a person",
  step_failed: "A step failed",
};

export const STATE_LABEL: Record<RunState, string> = {
  running: "running",
  waiting_review: "waiting for review",
  paused: "paused",
  succeeded: "finished",
  failed: "failed",
  cancelled: "cancelled",
};

/** Where a round's output lives in the app, when it has a page. */
export function outputHref(projectId: string, out: Round["output"]): string | null {
  if (!out) return null;
  const p = `/p/${projectId}`;
  switch (out.type) {
    case "premise_version":
      return `${p}/premise`;
    case "script_version":
      return `${p}/script`;
    case "critique":
      return `${p}/script?c=${out.id}`;
    case "breakdown_version":
      return `${p}/breakdown`;
    case "card_versions":
    case "references":
      return `${p}/cards`;
    default:
      return out.type.startsWith("keyframe") ? `${p}/shots` : null;
  }
}

const FIELDS = ["kind", "title", "model", "prompt", "after", "inputs", "gate", "settings"] as const;

/** Steps added, removed and changed (field by field) from `a` to `b`: the same shape the draft job returns. */
export function diffDefs(a: Definition, b: Definition): Diff {
  const before = new Map(a.steps.map((s) => [s.key, s]));
  const after = new Map(b.steps.map((s) => [s.key, s]));
  const changed: Diff["changed"] = [];
  for (const [key, s] of after) {
    const o = before.get(key);
    if (!o) continue;
    const fields: Record<string, { from: unknown; to: unknown }> = {};
    for (const f of FIELDS) {
      const x = (o as unknown as Record<string, unknown>)[f] ?? null;
      const y = (s as unknown as Record<string, unknown>)[f] ?? null;
      if (JSON.stringify(x) !== JSON.stringify(y)) fields[f] = { from: x, to: y };
    }
    if (Object.keys(fields).length) changed.push({ key, fields });
  }
  const kept = (m: Map<string, StepDef>, o: Map<string, StepDef>) => [...m.keys()].filter((k) => o.has(k));
  return {
    added: [...after.keys()].filter((k) => !before.has(k)),
    removed: [...before.keys()].filter((k) => !after.has(k)),
    changed,
    order_changed: JSON.stringify(kept(after, before)) !== JSON.stringify(kept(before, after)),
  };
}

/** A gate in words: "Gate B (a person)", "judge: story-rubric ≥ 0.7", "none". */
export function gateLabel(g: Gate): string {
  if (g.type === "none") return "none";
  const rubric = g.rubric_id ? `${g.rubric_id} ≥ ${g.pass_score ?? "?"}` : "";
  if (g.type === "judge") return `judge: ${rubric}`;
  return [g.stage_gate ? `${g.stage_gate}, a person` : "a person", rubric && `judged in draft runs: ${rubric}`].filter(Boolean).join("; ");
}
