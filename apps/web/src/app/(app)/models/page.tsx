// SPDX-License-Identifier: AGPL-3.0-or-later
import { Suspense } from "react";
import { ModelsPage } from "@/components/learning/ModelsPage";

export default function Page() {
  return (
    <Suspense>
      <ModelsPage />
    </Suspense>
  );
}
