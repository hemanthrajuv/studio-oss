// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// The left rail: every version, newest on top, with who made it (a person or the model), when, its name,
// its revision-colour edge and the approved tick. Script versions list their critiques underneath.

import type { WorkVersionSummary } from "@/lib/writing/api";

const ROLE: Record<string, string> = {
  draft: "draft",
  revision: "revision",
  hand: "by hand",
  pasted: "pasted",
  imported: "imported",
};

export function shortDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  } catch {
    return iso.slice(0, 10);
  }
}

export function byLine(v: Pick<WorkVersionSummary, "by_model" | "by_user" | "model">): string {
  if (v.by_model) return v.model ? `model · ${v.model}` : "model";
  return v.by_user?.name ?? "someone";
}

export function VersionStack({
  versions,
  current,
  onPick,
  currentCritique,
  onPickCritique,
  title = "Versions",
}: {
  versions: WorkVersionSummary[];
  current: string | null;
  onPick: (id: string) => void;
  currentCritique?: string | null;
  onPickCritique?: (versionId: string, critiqueId: string) => void;
  title?: string;
}) {
  return (
    <nav className="stack" aria-label={title}>
      <h4>{title}</h4>
      {versions.length === 0 ? (
        <p className="hint">None yet.</p>
      ) : (
        <ol>
          {[...versions]
            .sort((a, b) => a.n - b.n)
            .map((v) => (
              <li key={v.id}>
                <button
                  type="button"
                  aria-current={current === v.id && !currentCritique ? "true" : undefined}
                  onClick={() => onPick(v.id)}
                  data-version={v.n}
                  style={{ ["--tint" as string]: v.colour ? `var(--rev-${v.colour})` : undefined }}
                >
                  <span className="edge" aria-hidden="true" />
                  <span className="v">
                    {v.round != null && <span className="rnd">{String(v.round).padStart(2, "0")}</span>}
                    {v.name ? `${v.name}` : `Version ${v.n}`}
                    {v.approved && <span className="ok" aria-label="approved">✓</span>}
                  </span>
                  <span className="meta">
                    {v.name ? `v${v.n} · ` : ""}
                    {ROLE[v.role] ?? v.role} · {byLine(v)} · {shortDate(v.created_at)}
                  </span>
                </button>
                {onPickCritique &&
                  v.critiques?.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      className="crit"
                      aria-current={currentCritique === c.id ? "true" : undefined}
                      onClick={() => onPickCritique(v.id, c.id)}
                      data-critique={c.round}
                    >
                      <span className="rnd">{String(c.round).padStart(2, "0")}</span> critique
                      {c.score != null && ` · ${c.score.toFixed(2)}`}
                      {c.passed != null && (c.passed ? " · pass" : " · below pass")}
                    </button>
                  ))}
              </li>
            ))}
        </ol>
      )}
    </nav>
  );
}
