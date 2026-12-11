// SPDX-License-Identifier: AGPL-3.0-or-later
// agent-security shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import type { components } from "./schema";

type S = components["schemas"];

export type AgentsOverview = S["AgentsOut"];
export type AgentSwitch = S["SwitchOut"];
export type AgentPolicy = S["PolicyOut"];
export type AgentLimits = S["LimitsOut"];
export type AgentLimit = S["LimitRow"];
export type AgentCall = S["CallOut"];
export type AgentSettings = S["studio__agent__routes__SettingsOut"];

/** Every decision an audit row can carry (design: agent_calls.decision). */
export const DECISIONS = [
  "ran",
  "proposed",
  "confirmed",
  "dismissed",
  "refused_policy",
  "refused_permission",
  "rate_limited",
  "spend_limited",
  "paused",
  "fetch_refused",
  "secret_refused",
] as const;

export const DECISION_LABEL: Record<string, string> = {
  ran: "ran",
  proposed: "proposed",
  confirmed: "confirmed",
  dismissed: "dismissed",
  refused_policy: "refused by policy",
  refused_permission: "no permission",
  rate_limited: "rate limited",
  spend_limited: "spend limited",
  paused: "paused",
  fetch_refused: "fetch refused",
  secret_refused: "secret refused",
};

/** Pill tone for a decision: refusals are bad, pauses and limits need attention, the rest are plain. */
export function decisionTone(d: string): "neutral" | "stamp" | "flag" | "bad" {
  if (d.startsWith("refused") || d === "fetch_refused" || d === "secret_refused") return "bad";
  if (d === "paused" || d.endsWith("_limited")) return "flag";
  if (d === "confirmed" || d === "ran") return "stamp";
  return "neutral";
}

export const SCOPE_LABEL: Record<string, string> = {
  token: "MCP token",
  copilot_user: "Copilot, per person",
  agent: "Job agent",
};
export type AgentsStatus = S["StatusOut"];
