// SPDX-License-Identifier: AGPL-3.0-or-later
// evals-and-arena (web): variant and monitor runs, monitors, judges, label tasks and the arena.
// Hand-written from st-ea1's routes (studio/evals/*, studio/arena/*); regenerate schema.d.ts once they land.

export interface Variant {
  key: string;
  label: string;
  model: string;
  prompt_version_id: string;
  live?: boolean;
  scored: number;
  mean: number | null;
  passed: number;
  cost_usd: string;
  seconds_per_output: number | null;
}

/** A run from GET /evals/runs whose mode is "variants" or "monitor" (compare runs keep learning-loop's shape). */
export interface VariantRun {
  id: string;
  mode: "variants" | "monitor";
  status: string;
  stopped_reason: string | null;
  prompt_key: string;
  project_id: string | null;
  rubric_version_id: string;
  eval_set_ref: string;
  cases: number;
  monitor_id: string | null;
  quote_id: string | null;
  cost_usd: string | null;
  trace_id: string | null;
  created_at: string;
  finished_at: string | null;
  variants: Variant[];
  results: { case_id: string; variant: string; score: number | null; passed: boolean | null; media_id: string | null }[];
}

export interface MonitorRun {
  id: string;
  status: string;
  stopped_reason: string | null;
  cost_usd: string | null;
  created_at: string;
}

export interface Monitor {
  id: string;
  project_id: string;
  prompt_key: string;
  eval_set_ref: string;
  rubric_version_id: string;
  model: string;
  cadence: "daily" | "weekly";
  status: "active" | "paused" | "waiting_budget";
  monthly_budget_usd: string;
  month_spent_usd: string;
  run_quote_usd: string;
  approved_by: string | null;
  approved_at: string;
  tolerance: number;
  baseline_run_id: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
  drift_at: string | null;
  /** The last drift check (studio/evals/drift.check): set after the second finished run. */
  drift: {
    drift: boolean;
    cases: number;
    run_mean: number | null;
    baseline_mean: number | null;
    difference: number | null;
    interval: [number, number];
    tolerance: number;
    run_id: string;
    baseline_run_id: string;
  } | null;
  runs: MonitorRun[];
}

export interface MonitorQuote {
  quote_id: string;
  cadence: "daily" | "weekly";
  cases: number;
  outputs: number;
  run_usd: string;
  runs_per_month: number;
  month_usd: string;
  total_usd: string;
  warnings: { key: string; message?: string }[];
}

// ---- judges and label tasks (ea1 draft contract, evals-and-arena 4.1-4.3) ----

export type Interval = [number, number];

/** Calibration figures (evals-and-arena 4.3): the company's newest from labels, else the shipped ones. */
export interface Figures {
  n: number | null;
  agreement: number | null;
  kappa: number | null;
  false_pass: number | null;
  intervals: { agreement?: Interval; kappa?: Interval; false_pass?: Interval };
  per_criterion: Record<string, { n: number; agreement: number | null; kappa: number | null; false_pass: number | null; intervals?: Figures["intervals"] }>;
  human_kappa: number | null;
  status: string;
  computed_at: string | null;
  source: "shipped" | "labels";
}

/** GET /judges: a judge model × judge prompt version × rubric version. */
export interface Judge {
  ref: string;
  origin: "library" | "company";
  judge_model: string;
  judge_prompt_version: string;
  rubric_key: string;
  rubric_version_id: string;
  rubric_label: string;
  uses: number | null;
  status: "calibrated" | "provisional" | "failed" | "uncalibrated";
  figures: Figures | null;
}

export interface JudgeDetail extends Judge {
  history: Figures[]; // newest first
  label_tasks: { id: string; n: number; status: string; created_at: string }[];
}

/** GET /label-tasks/{id} */
export interface LabelTask {
  id: string;
  judge_ref: string;
  judge_model: string;
  rubric_key: string;
  rubric_label: string;
  n: number;
  status: "sampling" | "needs_scoring" | "open" | "done" | string;
  created_at: string;
  items?: number;
  labelled_by_me?: number;
  detail?: string;
}

/** GET /label-tasks/{id}/next: an output and its inputs with the rubric's criteria; never a judge result. */
export interface LabelItem {
  item_id: string;
  task_id: string;
  position: number;
  n: number;
  project_id: string;
  output: { kind: string; media_id: string | null; subject_id: string | null };
  inputs: Record<string, unknown>;
  criteria: { key: string; label: string; question: string }[];
}

/** POST …/label: the judge's own result comes back only now, after the person has labelled. */
export interface LabelResult {
  ok: boolean;
  remaining: number;
  judge: { passed: boolean | null; score: number | null };
  calibration: { status: string; n: number | null };
}

export interface PoolRow {
  id: string;
  title: string;
  subject_kind: "prompt" | "scenario" | "shot";
  subject_ref: string;
  source: "eval_run" | "take_pair";
  source_ref: string;
  project_id: string;
  status: "preparing" | "open" | "closed";
  battles: number;
  /** list only: battles this person has not voted on yet */
  left_for_me?: number;
  /** set when preparing the pool failed (it is then closed) */
  error: string | null;
  created_at: string;
}

export interface Rating {
  contender_id: string;
  display_name: string;
  ref_kind: string;
  ref_id: string;
  /** null until the first rating job has run */
  rating: number | null;
  ci_low: number | null;
  ci_high: number | null;
  wins: number;
  losses: number;
  both_bad: number;
  votes: number;
}

export interface Significance {
  winner: string;
  loser: string;
  significant: boolean;
  direct_votes: number;
  voters: number;
  needed_votes: number;
  needed_voters: number;
  diff: number;
  diff_ci: Interval;
  /** what is still missing, in words, when not significant */
  shortfall: string[];
}

export interface PoolDetail extends PoolRow {
  ratings: Rating[];
  decisive_votes: number;
  voters: number;
  left_win_rate: number | null;
  significance: Significance[];
  rated_at: string | null;
  /** when subject_kind is "prompt": the key and the company's live version, to mark the live contender */
  prompt_key: string | null;
  live_version_id: string | null;
  reasons: { code: string; label: string }[];
}

export type Side = "left" | "right";
export type Choice = Side | "skip" | "both_bad";

export interface Battle {
  battle_id: string;
  pool_id: string;
  input: { variables: Record<string, unknown> };
  sides: Side[];
  /** the same for both sides and the whole pool */
  media_kind: "image" | "video";
  media: Record<Side, string>;
  /** left: battles still to vote on (this one included); battles: all in the pool */
  progress: { left: number; battles: number };
}

export interface Reveal {
  battle_id: string;
  pool_id: string;
  left: { display_name: string; contender_id: string };
  right: { display_name: string; contender_id: string };
  my_vote: { choice: Choice; reason_code: string | null };
  /** in this voter's own orientation: tally.left belongs to left.display_name */
  tally: { left: number; right: number; both_bad: number; skip: number };
  notes: string[];
  /** null in a one-person workspace */
  voters: { name: string | null; choice: Choice; reason_code: string | null }[] | null;
}

/** "v7 on mock:image"; a variant given its own key (two variants may share a version and model) shows the key too. */
export const variantName = (v: Pick<Variant, "label" | "model"> & { key?: string }) => {
  const plain = `v${v.label} on ${v.model}`;
  return !v.key || v.key === `v${v.label} · ${v.model}` ? plain : `${v.key}: ${plain}`;
};

/** Wilson / bootstrap intervals as "0.71 (0.58–0.82)". */
export const withInterval = (x: number | null | undefined, ci?: Interval, digits = 2) =>
  x == null ? "—" : ci ? `${x.toFixed(digits)} (${ci[0].toFixed(digits)}–${ci[1].toFixed(digits)})` : x.toFixed(digits);

/** Both-bad reasons: review's fixed codes (studio/review/verdicts.REASONS); the vote route refuses others. The pool
 * detail sends the same list; this copy is the fallback while it loads. */
export const BOTH_BAD_REASONS: { code: string; label: string }[] = [
  { code: "looks_at_lens", label: "Looks at the lens" },
  { code: "wrong_outfit", label: "Wrong outfit" },
  { code: "duplicate_props", label: "Duplicate props" },
  { code: "face_morph", label: "Face morph" },
  { code: "wrong_scale", label: "Wrong scale" },
  { code: "continuity", label: "Continuity break" },
  { code: "other", label: "Other" },
];

