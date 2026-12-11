// SPDX-License-Identifier: AGPL-3.0-or-later
// Roles, labels and small helpers for the people screens (people-and-roles design.md).
// The permission decisions themselves live on the server; the web app only asks
// GET /me/permissions (see useCan) and never compares roles to decide what to show.

export const ROLES = ["owner", "producer", "director", "artist", "editor", "reviewer", "client"] as const;
export type RoleName = (typeof ROLES)[number];

export const ROLE_LABEL: Record<RoleName, string> = {
  owner: "Owner",
  producer: "Producer",
  director: "Director",
  artist: "Artist",
  editor: "Editor",
  reviewer: "Reviewer",
  client: "Client",
};

export const ROLE_HINT: Record<RoleName, string> = {
  owner: "Everything, including the workspace itself and other owners.",
  producer: "Runs the team: invites people, manages projects, shares and spend.",
  director: "Creates projects, edits and approves work.",
  artist: "Writes, revises and generates work.",
  editor: "Writes, revises and generates work.",
  reviewer: "Reads and comments.",
  client: "Sees only the projects and items shared with them.",
};

export function roleLabel(r: string): string {
  return (ROLE_LABEL as Record<string, string>)[r] ?? r;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** The absolute accept URL for an invitation token or path returned by the API. */
export function inviteUrl(linkOrToken: string): string {
  if (/^https?:\/\//.test(linkOrToken)) return linkOrToken;
  const path = linkOrToken.startsWith("/") ? linkOrToken : `/invite/${linkOrToken}`;
  return typeof window === "undefined" ? path : `${window.location.origin}${path}`;
}

export function usd(n: number | string): string {
  const v = typeof n === "string" ? Number(n) : n;
  return v.toLocaleString(undefined, { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
}
