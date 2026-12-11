// SPDX-License-Identifier: AGPL-3.0-or-later
import { Suspense } from "react";
import { CraftIndexPage } from "@/components/learning/CraftIndexPage";

export default function Page() {
  return (
    <Suspense>
      <CraftIndexPage />
    </Suspense>
  );
}
