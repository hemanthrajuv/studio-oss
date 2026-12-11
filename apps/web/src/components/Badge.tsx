// SPDX-License-Identifier: AGPL-3.0-or-later
import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "stamp" | "flag" | "bad";

/** Pill label. stamp = approved/live, flag = needs attention, bad = failed. */
export function Badge({ tone = "neutral", children }: { tone?: BadgeTone; children: ReactNode }) {
  return <span className={["pill", tone !== "neutral" && tone].filter(Boolean).join(" ")}>{children}</span>;
}
