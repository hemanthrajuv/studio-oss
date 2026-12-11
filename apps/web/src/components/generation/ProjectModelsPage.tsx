// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./generation.css";
import Link from "next/link";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { CatalogModel, Credit, ModelSettings, ProjectUsage } from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import { StepTable } from "./StepTable";

const USES: { value: ProjectUsage["intended_use"]; label: string; hint: string }[] = [
  { value: "private", label: "Private", hint: "Only for you: research-only models are fine." },
  { value: "commercial", label: "Commercial", hint: "Released or sold as your own work." },
  { value: "client", label: "Client", hint: "Made for a client who will use it." },
];

/** Project settings → Models: per-project model overrides, intended use and territories, and credits. */
export function ProjectModelsPage() {
  const { project } = useProject();
  const say = useToast();
  const id = useId();
  const canEdit = useCan("projects.edit", project.id);
  const [catalogue, setCatalogue] = useState<CatalogModel[] | null>(null);
  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [workspace, setWorkspace] = useState<ModelSettings | null>(null);
  const [credits, setCredits] = useState<Credit[] | null>(null);
  const [use, setUse] = useState<ProjectUsage["intended_use"]>("private");
  const [territories, setTerritories] = useState("");
  const [savedUsage, setSavedUsage] = useState<ProjectUsage | null>(null);
  const [busy, setBusy] = useState(false);
  const base = `/projects/${project.id}`;

  // `alive` lets the mount effect drop a stale load, so it cannot reset fields the user has started editing.
  const load = useCallback(async (alive: () => boolean = () => true) => {
    try {
      const [c, s, w, u, cr] = await Promise.all([
        api.get<CatalogModel[]>("/models"),
        api.get<ModelSettings>(`${base}/settings/models`),
        api.get<ModelSettings>("/settings/models"),
        api.get<ProjectUsage>(`${base}/usage`),
        api.get<Credit[]>(`${base}/credits`),
      ]);
      if (!alive()) return;
      setCatalogue(c);
      setSettings(s);
      setWorkspace(w);
      setCredits(cr);
      setSavedUsage(u);
      setUse(u.intended_use ?? "private");
      setTerritories((u.territories ?? []).join(", "));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the project's model settings.", { bad: true });
    }
  }, [base, say]);

  useEffect(() => {
    let alive = true;
    void load(() => alive);
    return () => {
      alive = false;
    };
  }, [load]);

  const setStep = async (step: string, band: string | null, modelId: string | null) => {
    setSettings(await api.put<ModelSettings>(`${base}/settings/models`, { step, band, model_id: modelId }));
    say(modelId ? "Project model saved." : "Back to the workspace's model.");
  };

  const saveUsage = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const u = await api.put<ProjectUsage>(`${base}/usage`, {
        intended_use: use,
        territories: territories.split(/[,\s]+/).filter(Boolean),
      });
      setSavedUsage(u);
      setTerritories((u.territories ?? []).join(", "));
      // licence warnings depend on the intended use
      setSettings(await api.get<ModelSettings>(`${base}/settings/models`));
      say("Intended use saved.");
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not save.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const usageChanged =
    savedUsage !== null &&
    (savedUsage.intended_use !== use ||
      (savedUsage.territories ?? []).join(",") !== territories.split(/[,\s]+/).filter(Boolean).map((t) => t.toUpperCase()).sort().join(","));

  return (
    <div className="wide">
      <h2 className="sec">Models</h2>
      <p className="lede2">
        This project uses the workspace&rsquo;s models unless you choose others here. What the project is for decides which
        licences need a warning before a run.
      </p>
      <div className="two">
        <div>
          <Card title="Model for each step">
            {settings && catalogue && workspace ? (
              <StepTable
                level="project"
                settings={settings}
                workspace={workspace}
                catalogue={catalogue}
                canEdit={canEdit}
                onSet={setStep}
              />
            ) : (
              <p className="muted">Loading…</p>
            )}
          </Card>
        </div>
        <aside className="margin">
          <section>
            <h4>Intended use</h4>
            <form onSubmit={saveUsage} noValidate>
              <div className="segs" role="radiogroup" aria-label="Intended use" style={{ marginBottom: 8 }}>
                {USES.map((u) => (
                  <label key={u.value} title={u.hint}>
                    <input
                      type="radio"
                      name={`${id}-use`}
                      value={u.value}
                      checked={use === u.value}
                      disabled={!canEdit}
                      onChange={() => setUse(u.value)}
                    />
                    {u.label}
                  </label>
                ))}
              </div>
              <p className="hint">{USES.find((u) => u.value === use)?.hint}</p>
              <Field label="Release territories" htmlFor={`${id}-terr`} hint="Codes, comma separated (US, EU, IN).">
                <Input id={`${id}-terr`} value={territories} disabled={!canEdit} onChange={(e) => setTerritories(e.target.value)} />
              </Field>
              {canEdit && (
                <Button type="submit" busy={busy} disabled={!usageChanged}>
                  Save
                </Button>
              )}
            </form>
          </section>
          <section>
            <h4>Credits</h4>
            {credits === null ? null : credits.length === 0 ? (
              <p className="hint">No model used so far asks for a credit line.</p>
            ) : (
              <ul className="notes" data-testid="credits">
                {credits.map((c) => (
                  <li key={c.model_id}>
                    {c.credit_line}
                    <small>{c.model_id}</small>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section>
            <h4>Budget</h4>
            <p className="hint">Paid runs are refused when they would pass the project&rsquo;s generation budget.</p>
            <Link className="btn" href={`/p/${project.id}/budget`}>
              Budget
            </Link>
          </section>
        </aside>
      </div>
    </div>
  );
}
