// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { BreakdownPage } from "@/components/preproduction/BreakdownPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <BreakdownPage projectId={projectId} />;
}
