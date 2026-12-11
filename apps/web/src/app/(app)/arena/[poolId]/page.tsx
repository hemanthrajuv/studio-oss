// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { PoolPage } from "@/components/arena/PoolPage";

export default function Page({ params }: { params: Promise<{ poolId: string }> }) {
  const { poolId } = use(params);
  return <PoolPage poolId={poolId} />;
}
