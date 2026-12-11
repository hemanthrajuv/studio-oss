// SPDX-License-Identifier: AGPL-3.0-or-later
import type { ReactNode } from "react";

/** What a blank page says: one or two sentences of prose and, if useful, the next action. */
export function EmptyState({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="blank" data-testid="empty-state">
      <p>{children}</p>
      {action}
    </div>
  );
}
