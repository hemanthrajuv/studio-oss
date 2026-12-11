// SPDX-License-Identifier: AGPL-3.0-or-later
import type { ReactNode } from "react";

export interface FieldProps {
  label: string;
  htmlFor: string;
  hint?: ReactNode;
  error?: string | null;
  children: ReactNode;
}

/** A labelled form row. The control inside should carry id={htmlFor}. */
export function Field({ label, htmlFor, hint, error, children }: FieldProps) {
  return (
    <div className="field">
      <label htmlFor={htmlFor}>{label}</label>
      {children}
      {hint && <small id={`${htmlFor}-hint`}>{hint}</small>}
      {error && (
        <span className="field-err" id={`${htmlFor}-err`} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
