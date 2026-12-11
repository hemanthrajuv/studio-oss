// SPDX-License-Identifier: AGPL-3.0-or-later
import { Suspense } from "react";
import { TracesPage } from "@/components/learning/TracesPage";

export default function Page() {
  return (
    <Suspense>
      <TracesPage />
    </Suspense>
  );
}
