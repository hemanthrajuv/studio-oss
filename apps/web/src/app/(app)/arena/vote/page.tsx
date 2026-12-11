// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { VotePage } from "@/components/arena/VotePage";

function Vote() {
  const pool = useSearchParams().get("pool") ?? "";
  return <VotePage key={pool} poolId={pool} />;
}

export default function Page() {
  return (
    <Suspense>
      <Vote />
    </Suspense>
  );
}
