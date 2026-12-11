// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// workflows 4.7: the board's "Run a workflow" button and this project's runs (newest first, live ones flagged).

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useCan } from "@/lib/session/useCan";
import { STATE_LABEL, workflows, type RunSummary } from "@/lib/workflows/api";
import { RunDialog } from "./RunDialog";

export function BoardWorkflows({ projectId }: { projectId: string }) {
  const canRun = useCan("workflows.run", projectId);
  const [open, setOpen] = useState(false);
  const [runs, setRuns] = useState<RunSummary[]>([]);

  useEffect(() => {
    if (!canRun) return;
    workflows.runs(projectId).then(setRuns, () => setRuns([]));
  }, [canRun, projectId]);

  if (!canRun) return null;
  return (
    <div className="row" style={{ flexWrap: "wrap", margin: "0 0 14px" }} data-testid="board-workflows">
      <Button size="small" onClick={() => setOpen(true)}>
        Run a workflow
      </Button>
      {runs.slice(0, 3).map((r) => (
        <Link key={r.id} href={`/p/${projectId}/runs/${r.id}`} className="small">
          {r.template_name} v{r.template_version} <Badge tone={r.state === "succeeded" ? "stamp" : r.state === "paused" || r.state === "waiting_review" ? "flag" : "neutral"}>{STATE_LABEL[r.state]}</Badge>
        </Link>
      ))}
      {open && <RunDialog projectId={projectId} open={open} onClose={() => setOpen(false)} />}
    </div>
  );
}
