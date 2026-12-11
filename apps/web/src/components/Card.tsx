// SPDX-License-Identifier: AGPL-3.0-or-later
import type { HTMLAttributes, ReactNode } from "react";

export interface CardProps extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  /** Optional page header line: bold title on the left, quiet meta or actions on the right. */
  title?: ReactNode;
  meta?: ReactNode;
  padded?: boolean;
}

/** A white page on the desk. */
export function Card({ title, meta, padded = true, className, children, ...rest }: CardProps) {
  return (
    <section className={["card", padded && "pad", className].filter(Boolean).join(" ")} {...rest}>
      {(title || meta) && (
        <div className="card-head">
          <b>{title}</b>
          <span>{meta}</span>
        </div>
      )}
      {children}
    </section>
  );
}
