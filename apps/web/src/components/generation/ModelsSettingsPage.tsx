// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./generation.css";
import Link from "next/link";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type CatalogModel, type ModelSettings } from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import { LicenceBadge, LicenceSource } from "./ModelBits";
import { StepTable } from "./StepTable";

/** Settings → Models: the workspace's model for each step and band, and the catalogue's licence facts. */
export function ModelsSettingsPage() {
  const say = useToast();
  const canManage = useCan("models.manage");
  const canProviders = useCan("providers.manage");
  const [catalogue, setCatalogue] = useState<CatalogModel[] | null>(null);
  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [editing, setEditing] = useState<CatalogModel | null>(null);

  const load = useCallback(async () => {
    try {
      const [c, s] = await Promise.all([api.get<CatalogModel[]>("/models"), api.get<ModelSettings>("/settings/models")]);
      setCatalogue(c);
      setSettings(s);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the models.", { bad: true });
    }
  }, [say]);

  useEffect(() => {
    void load();
  }, [load]);

  const setStep = async (step: string, band: string | null, modelId: string | null) => {
    setSettings(await api.put<ModelSettings>("/settings/models", { step, band, model_id: modelId }));
    say(modelId ? "Model saved." : "Setting cleared.");
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Models</h1>
        <p className="lede2">
          The model each step uses across the workspace. A project can choose its own in its settings. Video steps can
          name a model per shot complexity, and the shot list suggests it.
        </p>
        <div className="two">
          <div>
            <Card title="Model for each step">
              {settings && catalogue ? (
                <StepTable level="company" settings={settings} catalogue={catalogue} canEdit={canManage} onSet={setStep} />
              ) : (
                <p className="muted">Loading…</p>
              )}
            </Card>
            <Card title="Catalogue" meta={catalogue ? `${catalogue.length} models` : undefined} style={{ marginTop: 18 }}>
              <div className="table-wrap">
                <table className="gen-table" data-testid="catalogue">
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Provider</th>
                      <th>Licence</th>
                      <th>Price</th>
                      {canManage && <th />}
                    </tr>
                  </thead>
                  <tbody>
                    {(catalogue ?? []).map((m) => (
                      <tr key={m.model_id} data-model={m.model_id}>
                        <td>
                          <b>
                            {m.label}
                            <small className="mono">{m.model_id}</small>
                          </b>
                          {m.available ? null : (
                            <div className="why">
                              <Badge tone="flag">not available</Badge> {m.reason}
                            </div>
                          )}
                        </td>
                        <td className="small">
                          {m.provider_label}
                          <div className="why">
                            {m.kind} · up to {m.max_refs} reference{m.max_refs === 1 ? "" : "s"}
                            {m.supports_seed ? " · seed" : ""}
                          </div>
                        </td>
                        <td>
                          <LicenceBadge licence={m.licence} />
                          {m.licence.credit_line && <div className="why">Credit: {m.licence.credit_line}</div>}
                          <LicenceSource licence={m.licence} />
                        </td>
                        <td className="small">
                          {m.price_basis}
                          {m.notes && <div className="why">{m.notes}</div>}
                        </td>
                        {canManage && (
                          <td>
                            <Button size="small" variant="quiet" onClick={() => setEditing(m)} aria-label={`Edit licence of ${m.label}`}>
                              Edit licence
                            </Button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
          <aside className="margin">
            <section>
              <h4>Where models come from</h4>
              <p className="hint">
                Each provider offers its models. One that is not set up yet is listed as not available, with the reason.
              </p>
              {canProviders && (
                <Link className="btn" href="/settings/providers">
                  Providers
                </Link>
              )}
            </section>
            <section>
              <h4>Licences</h4>
              <p className="hint">
                Studio ships licence facts for known models. Correct them here with a link to the licence; a project warns
                when a model does not fit its intended use or release territories.
              </p>
            </section>
          </aside>
        </div>
      </div>
      <LicenceDialog
        model={editing}
        onClose={() => setEditing(null)}
        onSaved={(m) => {
          setCatalogue((c) => (c ?? []).map((x) => (x.model_id === m.model_id ? m : x)));
          setEditing(null);
          say("Licence facts saved.");
        }}
      />
    </WorkspaceShell>
  );
}

function LicenceDialog({ model, onClose, onSaved }: { model: CatalogModel | null; onClose: () => void; onSaved: (m: CatalogModel) => void }) {
  const id = useId();
  const [commercial, setCommercial] = useState<"yes" | "no" | "unknown">("unknown");
  const [research, setResearch] = useState(false);
  const [barred, setBarred] = useState("");
  const [credit, setCredit] = useState("");
  const [source, setSource] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!model) return;
    const l = model.licence;
    setCommercial(l.commercial_use === true ? "yes" : l.commercial_use === false ? "no" : "unknown");
    setResearch(Boolean(l.research_only));
    setBarred(l.barred_territories.join(", "));
    setCredit(l.credit_line ?? "");
    setSource(l.source_url ?? "");
    setError(null);
  }, [model]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!model) return;
    setBusy(true);
    setError(null);
    try {
      const m = await api.patch<CatalogModel>(`/models/${encodeURIComponent(model.model_id)}/licence`, {
        commercial_use: commercial === "unknown" ? null : commercial === "yes",
        research_only: research,
        barred_territories: barred.split(/[,\s]+/).filter(Boolean),
        credit_line: credit.trim() || null,
        source_url: source.trim() || null,
      });
      onSaved(m);
    } catch (err) {
      const r = err instanceof ApiError ? refusal(err.body) : {};
      setError(r.message ?? (err instanceof Error ? err.message : "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={model !== null} onClose={onClose} title={model ? `Licence: ${model.label}` : "Licence"}>
      <form onSubmit={save} noValidate>
        <div className="checks">
          <label>
            Commercial use
            <select value={commercial} onChange={(e) => setCommercial(e.target.value as typeof commercial)}>
              <option value="unknown">Unknown</option>
              <option value="yes">Allowed</option>
              <option value="no">Not allowed</option>
            </select>
          </label>
          <label>
            <input type="checkbox" checked={research} onChange={(e) => setResearch(e.target.checked)} /> Research only
          </label>
        </div>
        <Field label="Barred territories" htmlFor={`${id}-bar`} hint="Codes, comma separated (US, EU, UK, KR).">
          <Input id={`${id}-bar`} value={barred} onChange={(e) => setBarred(e.target.value)} />
        </Field>
        <Field label="Credit line" htmlFor={`${id}-credit`}>
          <Input id={`${id}-credit`} value={credit} maxLength={500} onChange={(e) => setCredit(e.target.value)} />
        </Field>
        <Field label="Licence link" htmlFor={`${id}-src`} error={error}>
          <Input id={`${id}-src`} type="url" value={source} placeholder="https://" onChange={(e) => setSource(e.target.value)} />
        </Field>
        <div className="row">
          <Button type="submit" variant="primary" busy={busy}>
            Save
          </Button>
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
