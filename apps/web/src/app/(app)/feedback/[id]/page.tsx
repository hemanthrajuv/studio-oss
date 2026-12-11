// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { ClusterPage } from "@/components/learning/ClusterPage";

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ClusterPage key={id} clusterId={id} />;
}
