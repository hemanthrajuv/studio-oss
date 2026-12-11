// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Badge } from "@/components/Badge";
import { licenceTone, type CatalogModel, type Licence } from "@/lib/api/generation";

/** The licence summary as a pill ("research only", "commercial use allowed", "barred in US, EU"). */
export function LicenceBadge({ licence }: { licence: Licence }) {
  return (
    <span data-testid="licence-badge" title={licence.note ?? undefined}>
      <Badge tone={licenceTone(licence)}>{licence.summary}</Badge>
    </span>
  );
}

/** An http(s) link or null: never render javascript: or data: addresses as links. */
export function safeHttpUrl(u?: string | null): string | null {
  if (!u) return null;
  try {
    const p = new URL(u);
    return p.protocol === "https:" || p.protocol === "http:" ? p.href : null;
  } catch {
    return null;
  }
}

/** Source link and check date of a licence, when known. */
export function LicenceSource({ licence }: { licence: Licence }) {
  const href = safeHttpUrl(licence.source_url);
  if (!href && !licence.checked_at) return null;
  return (
    <div className="lic-link">
      {href && (
        <a href={href} target="_blank" rel="noreferrer noopener">
          Licence source
        </a>
      )}
      {licence.checked_at && <> · checked {licence.checked_at}</>}
    </div>
  );
}

export interface ModelPickerProps {
  id?: string;
  label: string;
  step: string;
  value: string | null;
  catalogue: CatalogModel[];
  /** The option shown for "no setting here", e.g. "Not chosen" or "Workspace default (mock:image)". */
  emptyLabel: string;
  disabled?: boolean;
  onChange: (modelId: string | null) => void;
}

/**
 * A select over the catalogue models that can do this step. Models that cannot run yet are listed
 * but disabled with their reason, so a maker sees why a model is missing rather than not seeing it.
 */
export function ModelPicker({ id, label, step, value, catalogue, emptyLabel, disabled, onChange }: ModelPickerProps) {
  const fits = catalogue.filter((m) => m.steps.includes(step));
  const known = value === null || fits.some((m) => m.model_id === value);
  return (
    <select
      id={id}
      aria-label={label}
      value={value ?? ""}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value || null)}
    >
      <option value="">{emptyLabel}</option>
      {!known && value && <option value={value}>{value} (no longer offered)</option>}
      {fits.map((m) => (
        <option key={m.model_id} value={m.model_id} disabled={!m.available && m.model_id !== value} title={m.reason ?? undefined}>
          {m.label} · {m.provider_label}
          {m.available ? "" : " (not available)"}
        </option>
      ))}
    </select>
  );
}

export function modelById(catalogue: CatalogModel[], id: string | null | undefined): CatalogModel | undefined {
  return id ? catalogue.find((m) => m.model_id === id) : undefined;
}
