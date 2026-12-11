// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Where a writing page shows its stage gate (Gate A on Premise, Gate B on Script): projects-and-board's
// shared Gate panel, found by stage kind. This wrapper is the one place the writing pages depend on it.

import { GatePanel, type GateState } from "@/components/board/GatePanel";
import { useWriting } from "./WritingShell";

export type { GateState };

export function GateSlot({
  stageKind,
  refreshKey,
  onState,
  onChange,
}: {
  stageKind: "premise" | "script";
  refreshKey?: unknown;
  onState?: (s: GateState) => void;
  onChange?: () => void | Promise<void>;
}) {
  const { projectId, reload } = useWriting();
  return (
    <div data-testid={`gate-${stageKind}`}>
      <GatePanel projectId={projectId} stageKind={stageKind} refreshKey={refreshKey} onState={onState} onChange={onChange ?? reload} />
    </div>
  );
}
