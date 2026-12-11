// SPDX-License-Identifier: AGPL-3.0-or-later
// review-and-approval shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import type { components, paths } from "./schema";

type S = components["schemas"];

export type SubjectKind = "keyframe" | "take";
export type Subject = S["SubjectOut"];
export type Review = S["ReviewOut"];
export type Verdict = S["VerdictOut"];
export type VerdictResult = S["VerdictResult"];
export type Flag = S["FlagOut"];
export type Mark = S["MarkOut"];
export type CheckBrief = S["CheckBrief"];
export type Check = S["CheckOut"];
export type QueueItem = S["QueueItem"];
export type Queue = S["QueueOut"];
export type Compare = S["CompareOut"];
export type DiffRow = S["DiffRow"];
/** Typed from the route: another SettingsOut exists, so the schema name carries a module prefix. */
export type ReviewSettings = paths["/api/projects/{project_id}/review-settings"]["get"]["responses"][200]["content"]["application/json"];
export type Comment = S["CommentOut"];
export type Comments = S["CommentsOut"];
export type Deliverable = S["DeliverableOut"];
export type Round = S["RoundOut"];
export type ClientLink = Deliverable["links"][number];
export type NewLink = S["NewLinkOut"];
export type GuestView = S["GuestView"];
export type GuestItem = S["GuestItem"];
export type GuestComment = S["GuestComment"];
export type Member = S["MemberOut"];

/** One stroke of a frame drawing, in 0..1 coordinates of the frame. */
export interface Stroke {
  kind: "line" | "arrow" | "circle" | "rect";
  points: [number, number][];
  color?: string | null;
  width?: number | null;
}

/** The keyframe gate's state for one version, from GET /review/keyframe/{id}. */
export interface GateState {
  gate: string;
  enabled: boolean;
  open: boolean;
  approver: Approver;
}

export interface Approver {
  id: string | null;
  name: string;
  role: string | null;
  source: string;
}

/** A gate rule of the project (GET /projects/{id}/review-gates). */
export interface GateRule {
  gate: string;
  label: string;
  enabled: boolean;
  approver: Approver;
  approver_user_id: string | null;
  approver_role: string | null;
  updated_at: string | null;
}

/** The 409 `gate_blocked` body: which gate, which item and version, and whom it waits on. */
export interface GateBlocked {
  error: "gate_blocked";
  message: string;
  gate: string;
  gate_label?: string;
  subject: { kind: string; id: string; label: string };
  version: { id: string; label: string };
  approver: Approver;
}

/** Read a 409 gate_blocked body (top level or under `detail`), or null for any other refusal. */
export function gateBlocked(body: unknown): GateBlocked | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  const o = (b.detail && typeof b.detail === "object" && !Array.isArray(b.detail) ? b.detail : b) as Record<string, unknown>;
  if (o.error !== "gate_blocked") return null;
  const message = String(o.message ?? (typeof b.detail === "string" ? b.detail : "") ?? "");
  return { ...(o as unknown as GateBlocked), message };
}

/** The sentence a blocked Animate button shows: "12B Draft 3 is waiting for sign-off by Dana." */
export function gateSentence(label: string, a: Approver, you?: string | null): string {
  const who = you && a.id === you ? "you" : a.name;
  return `${label} is waiting for sign-off by ${who}.`;
}

export const REASON_LABELS: Record<string, string> = {
  looks_at_lens: "looks at the lens",
  wrong_outfit: "wrong outfit",
  duplicate_props: "duplicate props",
  face_morph: "face morph",
  wrong_scale: "wrong scale",
  continuity: "continuity break",
  other: "other",
};

export function subjectPath(projectId: string, kind: string, id: string) {
  return `/p/${encodeURIComponent(projectId)}/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`;
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function pct(score: number | null | undefined): string {
  return score === null || score === undefined ? "—" : `${Math.round(score * 100)}%`;
}

export function seconds(s: number): string {
  return `${s.toFixed(1)} s`;
}
