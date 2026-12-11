// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { TakesView } from "@/components/takes/TakesView";

export default function Page({ params }: { params: Promise<{ shotId: string }> }) {
  const { shotId } = use(params);
  return <TakesView key={shotId} shotId={shotId} />;
}
