// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { ShotsPage } from "@/components/preproduction/ShotsPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <ShotsPage key={projectId} projectId={projectId} />;
}
