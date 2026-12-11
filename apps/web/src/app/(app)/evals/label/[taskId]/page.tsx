// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { LabelPage } from "@/components/evals/LabelPage";

export default function Page({ params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = use(params);
  return <LabelPage taskId={taskId} />;
}
