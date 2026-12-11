// SPDX-License-Identifier: AGPL-3.0-or-later
import { Suspense } from "react";
import { EvalsPage } from "@/components/learning/EvalsPage";

export default function Page() {
  return (
    <Suspense>
      <EvalsPage />
    </Suspense>
  );
}
