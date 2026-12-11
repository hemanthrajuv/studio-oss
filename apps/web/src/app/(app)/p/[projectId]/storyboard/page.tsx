// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { StoryboardPage } from "@/components/preproduction/StoryboardPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <StoryboardPage key={projectId} projectId={projectId} />;
}
