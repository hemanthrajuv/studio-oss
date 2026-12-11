// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use, type ReactNode } from "react";
import { ProjectShell } from "@/components/board/ProjectShell";

export default function ProjectLayout({ params, children }: { params: Promise<{ projectId: string }>; children: ReactNode }) {
  const { projectId } = use(params);
  return (
    <ProjectShell key={projectId} projectId={projectId}>
      {children}
    </ProjectShell>
  );
}
