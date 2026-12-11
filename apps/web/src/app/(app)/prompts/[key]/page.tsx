// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense, use } from "react";
import { useSearchParams } from "next/navigation";
import { PromptPage } from "@/components/learning/PromptPage";

function WithVersion({ k }: { k: string }) {
  const v = useSearchParams().get("v"); // e.g. the candidate a feedback cluster just made (learning-loop 5.3)
  return <PromptPage key={`${k}:${v ?? ""}`} promptKey={decodeURIComponent(k)} version={v} />;
}

export default function Page({ params }: { params: Promise<{ key: string }> }) {
  const { key } = use(params);
  return (
    <Suspense>
      <WithVersion k={key} />
    </Suspense>
  );
}
