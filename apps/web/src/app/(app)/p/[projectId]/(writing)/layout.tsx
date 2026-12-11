// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Writing stages (development-stages): brainstorm, premise, script, facts. Sits inside the project
// layout's ProjectShell; adds the writing state, the writing tabs and the read-aloud bar.
import { use, type ReactNode } from "react";
import { WritingShell } from "@/components/writing/WritingShell";

export default function WritingLayout({ params, children }: { params: Promise<{ projectId: string }>; children: ReactNode }) {
  const { projectId } = use(params);
  return <WritingShell projectId={projectId}>{children}</WritingShell>;
}
