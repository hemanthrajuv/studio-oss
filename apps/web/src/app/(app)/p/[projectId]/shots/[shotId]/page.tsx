// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { ShotWorkspace } from "@/components/generation/ShotWorkspace";

export default function Page({ params }: { params: Promise<{ shotId: string }> }) {
  const { shotId } = use(params);
  return <ShotWorkspace key={shotId} shotId={shotId} />;
}
