// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { MusicPage } from "@/components/preproduction/MusicPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <MusicPage projectId={projectId} />;
}
