// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense } from "react";
import { BrainstormPage } from "@/components/writing/BrainstormPage";

export default function Page() {
  return (
    <Suspense>
      <BrainstormPage />
    </Suspense>
  );
}
