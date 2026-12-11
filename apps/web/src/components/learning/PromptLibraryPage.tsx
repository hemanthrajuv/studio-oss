// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { enc, pct, type PromptRow } from "@/lib/api/learning";

/** Screen 10, list: prompts by scenario and model, each with its live version, candidates, uses and approval. */
export function PromptLibraryPage() {
  const [rows, setRows] = useState<PromptRow[] | null>(null);
  const [denied, setDenied] = useState<string | null>(null);
  const [scenario, setScenario] = useState<string>("all");
  const [model, setModel] = useState<string>("all");

  useEffect(() => {
    api.get<PromptRow[]>("/prompts").then(setRows, (e) =>
      setDenied(e instanceof ApiError && e.status === 403 ? "The prompt library is for the production team." : String(e.message ?? e)),
    );
  }, []);

  const scenarios = useMemo(() => [...new Set((rows ?? []).map((r) => r.scenario ?? "general"))].sort(), [rows]);
  const models = useMemo(() => [...new Set((rows ?? []).flatMap((r) => r.model_families))].sort(), [rows]);
  const list = (rows ?? []).filter(
    (r) => (scenario === "all" || (r.scenario ?? "general") === scenario) && (model === "all" || r.model_families.includes(model)),
  );

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Prompt library</h1>
        <p className="lede2">
          Prompts that worked, sorted by scenario and the models they were tested on. Every version says why it was made and
          how it scored, so a mistake fixed once stays fixed.
        </p>
        {denied ? (
          <EmptyState>
            {denied}
          </EmptyState>
        ) : !rows ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <div className="ll-filters" role="group" aria-label="Scenario">
              <button type="button" aria-pressed={scenario === "all"} onClick={() => setScenario("all")}>
                All scenarios
              </button>
              {scenarios.map((s) => (
                <button type="button" key={s} aria-pressed={scenario === s} onClick={() => setScenario(s)}>
                  {s.replace(/-/g, " ")}
                </button>
              ))}
            </div>
            <div className="ll-filters" role="group" aria-label="Model">
              <button type="button" aria-pressed={model === "all"} onClick={() => setModel("all")}>
                All models
              </button>
              {models.map((m) => (
                <button type="button" key={m} aria-pressed={model === m} onClick={() => setModel(m)}>
                  {m}
                </button>
              ))}
            </div>
            {list.length === 0 ? (
              <p className="muted">No prompt matches these filters.</p>
            ) : (
              <ul className="plist" data-testid="prompt-list">
                {list.map((p) => (
                  <li key={p.key} data-prompt={p.key}>
                    <Link href={`/prompts/${enc(p.key)}`}>
                      <b>{p.title}</b>
                      <span className="pills">
                        <span className="pill live">v{p.live.label} live</span>
                        {p.candidates.map((c) => (
                          <span key={c.id} className="pill flag">
                            v{c.label} to test
                          </span>
                        ))}
                      </span>
                      <span className="muted small">
                        <span className="mono">{p.key}</span> · {(p.scenario ?? "general").replace(/-/g, " ")} ·{" "}
                        {p.model_families.join(", ")} · used {p.uses}×
                      </span>
                      <span className="muted small">approval {pct(p.approval_rate)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}
