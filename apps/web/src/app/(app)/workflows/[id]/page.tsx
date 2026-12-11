// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense, use } from "react";
import { WorkflowEditor } from "@/components/workflows/WorkflowEditor";

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <Suspense>
      <WorkflowEditor key={id} templateId={decodeURIComponent(id)} />
    </Suspense>
  );
}
