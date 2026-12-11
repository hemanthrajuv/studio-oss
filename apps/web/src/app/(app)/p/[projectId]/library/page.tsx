// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { LibraryPage } from "@/components/preproduction/LibraryPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <LibraryPage key={projectId} projectId={projectId} />;
}
