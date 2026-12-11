// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { Suspense } from "react";
import { ScriptPage } from "@/components/writing/ScriptPage";

export default function Page() {
  return (
    <Suspense>
      <ScriptPage />
    </Suspense>
  );
}
