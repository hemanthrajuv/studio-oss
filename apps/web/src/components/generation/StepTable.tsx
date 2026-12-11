// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Fragment, useState } from "react";
import { useToast } from "@/components/Toast";
import { ApiError } from "@/lib/api/client";
import { BANDED_STEPS, BANDS, refusal, type CatalogModel, type ModelSettings } from "@/lib/api/generation";
import { LicenceBadge, ModelPicker, modelById } from "./ModelBits";

const BAND_LABEL: Record<string, string> = { simple: "Simple shots", medium: "Medium shots", hard: "Hard shots" };

export interface StepTableProps {
  level: "company" | "project";
  settings: ModelSettings;
  /** For the project table: the workspace's settings, shown as each step's default. */
  workspace?: ModelSettings;
  catalogue: CatalogModel[];
  canEdit: boolean;
  onSet: (step: string, band: string | null, modelId: string | null) => Promise<void>;
}

/**
 * One row per generation step with a catalogue picker, the licence badge, price basis and notes;
 * video steps get a row per complexity band underneath (the shot list suggests the band's model).
 */
export function StepTable({ level, settings, workspace, catalogue, canEdit, onSet }: StepTableProps) {
  const say = useToast();
  const [busy, setBusy] = useState<string | null>(null);

  const own = (step: string, band: string | null) =>
    settings.settings.find((s) => s.step === step && (s.band ?? null) === band)?.model_id ?? null;
  const theirs = (step: string, band: string | null) =>
    workspace?.settings.find((s) => s.step === step && (s.band ?? null) === band)?.model_id ?? null;
  const labelOf = (id: string | null) => modelById(catalogue, id)?.label ?? id;

  const set = async (step: string, band: string | null, modelId: string | null) => {
    const key = `${step}:${band ?? ""}`;
    setBusy(key);
    try {
      await onSet(step, band, modelId);
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      say(r.message ?? (e instanceof Error ? e.message : "Could not save the model."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const emptyFor = (step: string, band: string | null) => {
    if (level === "company") return band ? "Same as the step" : "Not chosen";
    const w = theirs(step, band);
    if (band) return w ? `Workspace's: ${labelOf(w)}` : "Same as the step";
    return w ? `Workspace default: ${labelOf(w)}` : "Workspace default (not chosen)";
  };

  const info = (modelId: string | null | undefined) => {
    const m = modelById(catalogue, modelId);
    if (!m) return <td colSpan={2} />;
    return (
      <>
        <td>
          <LicenceBadge licence={m.licence} />
          {!m.available && <div className="why">{m.reason}</div>}
        </td>
        <td className="small">
          {m.price_basis}
          {m.notes && <div className="why">{m.notes}</div>}
        </td>
      </>
    );
  };

  return (
    <div className="table-wrap">
      <table className="gen-table" data-testid={`steps-${level}`}>
        <thead>
          <tr>
            <th style={{ width: "22%" }}>Step</th>
            <th style={{ width: "34%" }}>Model</th>
            <th>Licence</th>
            <th>Price</th>
          </tr>
        </thead>
        <tbody>
          {settings.steps.map((st) => {
            const value = own(st.step, null);
            return (
              <Fragment key={st.step}>
                <tr data-step={st.step}>
                  <td>
                    <b>
                      {st.label}
                      <small>{st.kind}</small>
                    </b>
                  </td>
                  <td>
                    <ModelPicker
                      label={`${st.label} model`}
                      step={st.step}
                      value={value}
                      catalogue={catalogue}
                      emptyLabel={emptyFor(st.step, null)}
                      disabled={!canEdit || busy === `${st.step}:`}
                      onChange={(id) => void set(st.step, null, id)}
                    />
                    {!st.model_id && st.message && (
                      <div className="why">
                        {level === "company" ? "No model yet: runs of this step are refused until one is chosen here." : st.message}
                      </div>
                    )}
                    {level === "project" && st.model_id && !value && (
                      <div className="why">Uses {labelOf(st.model_id)} from the workspace.</div>
                    )}
                    {(st.warnings ?? []).map((w, i) => (
                      <div className="warn" key={i} role="note">
                        {String((w as { message?: unknown }).message ?? "")}
                      </div>
                    ))}
                  </td>
                  {info(st.model_id)}
                </tr>
                {BANDED_STEPS.has(st.step) &&
                  BANDS.map((band) => {
                    const v = own(st.step, band);
                    return (
                      <tr className="band" key={band} data-step={st.step} data-band={band}>
                        <td>{BAND_LABEL[band]}</td>
                        <td>
                          <ModelPicker
                            label={`${st.label} model for ${band} shots`}
                            step={st.step}
                            value={v}
                            catalogue={catalogue}
                            emptyLabel={emptyFor(st.step, band)}
                            disabled={!canEdit || busy === `${st.step}:${band}`}
                            onChange={(id) => void set(st.step, band, id)}
                          />
                        </td>
                        {v ? info(v) : <td colSpan={2} />}
                      </tr>
                    );
                  })}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
