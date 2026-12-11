// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { RunPage } from "@/components/workflows/RunPage";

export default function Page({ params }: { params: Promise<{ projectId: string; runId: string }> }) {
  const { projectId, runId } = use(params);
  return <RunPage key={runId} projectId={projectId} runId={runId} />;
}
