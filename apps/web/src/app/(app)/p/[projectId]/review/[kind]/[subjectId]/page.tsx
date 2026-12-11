// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { ReviewSubjectPage } from "@/components/review/ReviewSubjectPage";

export default function Page({ params }: { params: Promise<{ kind: string; subjectId: string }> }) {
  const { kind, subjectId } = use(params);
  return <ReviewSubjectPage key={`${kind}:${subjectId}`} kind={kind} subjectId={subjectId} />;
}
