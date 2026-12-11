// SPDX-License-Identifier: AGPL-3.0-or-later
// Shapes and small helpers for the projects-and-board screens (desk, board, gates, tasks, activity,
// budget, stages). Types alias the generated OpenAPI schema where the API defines them.

export const STAGE_KINDS = [
  "premise",
  "script",
  "breakdown",
  "preproduction",
  "music",
  "references",
  "generation",
  "review",
  "edit",
  "delivery",
] as const;
export type StageKind = (typeof STAGE_KINDS)[number];

export const KIND_LABEL: Record<string, string> = {
  premise: "Premise",
  script: "Script",
  breakdown: "Breakdown",
  preproduction: "Pre-production",
  music: "Music",
  references: "References",
  generation: "Generation",
  review: "Review",
  edit: "Edit",
  delivery: "Delivery",
};

export type TaskStatus = "todo" | "doing" | "review" | "done";
export const STATUS_LABEL: Record<TaskStatus, string> = {
  todo: "To do",
  doing: "In progress",
  review: "In review",
  done: "Done",
};

/** "Gate A", "Sign-off" or "" for a stage's gate code. */
export function gateLabel(gate: string | null | undefined): string {
  if (!gate) return "";
  if (gate === "signoff") return "Sign-off";
  return gate.length <= 2 ? `Gate ${gate.toUpperCase()}` : gate;
}

export function shortDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = iso.length === 10 ? new Date(`${iso}T00:00:00`) : new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const same = d.toDateString() === today.toDateString();
  return same
    ? d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString(undefined, { day: "numeric", month: "short" }) +
        " " +
        d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

export function isOverdue(due: string | null | undefined): boolean {
  if (!due) return false;
  const d = new Date(`${due.slice(0, 10)}T23:59:59`);
  return d.getTime() < Date.now();
}

export function money(n: number | string | null | undefined): string {
  if (n === null || n === undefined || n === "") return "—";
  const v = typeof n === "string" ? Number(n) : n;
  return v.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 2 });
}

export function hours(n: number | string | null | undefined): string {
  if (n === null || n === undefined || n === "") return "—";
  const v = typeof n === "string" ? Number(n) : n;
  return `${v.toLocaleString(undefined, { maximumFractionDigits: 1 })} h`;
}

export function pid(id: string) {
  return encodeURIComponent(id);
}
