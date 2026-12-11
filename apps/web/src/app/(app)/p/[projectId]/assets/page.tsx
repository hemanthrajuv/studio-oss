// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { ProjectPage } from "@/components/project/ProjectPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <ProjectPage key={projectId} projectId={projectId} />;
}
