// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { CardsPage } from "@/components/preproduction/CardsPage";

export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <CardsPage key={projectId} projectId={projectId} />;
}
