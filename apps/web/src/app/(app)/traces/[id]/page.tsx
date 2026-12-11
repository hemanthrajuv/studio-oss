// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense, use } from "react";
import { useSearchParams } from "next/navigation";
import { TracePage } from "@/components/learning/TracePage";

function WithSpan({ id }: { id: string }) {
  const span = useSearchParams().get("span");
  return <TracePage key={id} traceId={id} spanId={span} />;
}

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <Suspense>
      <WithSpan id={id} />
    </Suspense>
  );
}
