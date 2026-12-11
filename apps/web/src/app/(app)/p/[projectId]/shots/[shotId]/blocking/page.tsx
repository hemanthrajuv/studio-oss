// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { BlockingPanel } from "@/components/takes/BlockingPanel";

export default function Page({ params }: { params: Promise<{ shotId: string }> }) {
  const { shotId } = use(params);
  return <BlockingPanel key={shotId} shotId={shotId} />;
}
