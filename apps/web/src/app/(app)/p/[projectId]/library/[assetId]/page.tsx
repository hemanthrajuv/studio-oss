// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { AssetPage } from "@/components/preproduction/AssetPage";

export default function Page({ params }: { params: Promise<{ projectId: string; assetId: string }> }) {
  const { projectId, assetId } = use(params);
  return <AssetPage key={assetId} assetId={assetId} projectId={projectId} />;
}
